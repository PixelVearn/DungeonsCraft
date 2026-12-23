"""
inventory.py
------------
The player's OWN carried-item state and its click-driven interaction:
the 9-slot hotbar + main inventory grid, equipped armor/off-hand, the
always-available 2x2 basic crafting grid, and whatever item is
currently being drag-and-dropped between slots.

Deliberately does NOT include chest, crafting-table, anvil, or furnace
interaction — those are world OBJECTS the player opens and interacts
with (they live at a specific tile, persist their contents to a cache
keyed by that tile, get drawn with a different sprite while open,
etc.), not part of "the inventory system" in the sense this module
means it. game_panel.py keeps that world-object logic, but calls into
this module's add_item()/stack_cap()/merge_stack() for the shared
stacking primitives — same relationship game_panel.py already has with
SoundManager, ItemDropSystem, or LightingSystem: those systems are
called INTO, not folded into game_panel.py itself, and Inventory
follows that same shape.

Usage from game_panel.py:

    from inventory import Inventory

    # in __init__, after self.ui and self.screen exist:
    self.inventory = Inventory(
        ui=self.ui,
        screen_size_fn=lambda: (self.screen.get_width(), self.screen.get_height()),
        toss_callback=self._toss_item_in_front,
    )

Every piece of state that used to live directly on GamePanel
(_slots, equipped, inventory, _selected_slot, _dragging, _drag_src,
_drag_src_area) now lives on this Inventory instance instead —
GamePanel exposes them as thin forwarding properties (see
game_panel.py's "Inventory forwarding" section) so external files that
already read/write gp._slots, gp.equipped, gp.inventory directly
(save_manager.py, key_handler.py, debug_overlay.py) keep working
completely unmodified. Internal game_panel.py code that used to
reference self._slots etc. directly now goes through self.inventory.*
instead — see this class's method docstrings for the exact new names.
"""
from __future__ import annotations

from typing import Callable

from dungeonscraft.gameplay import crafting
from dungeonscraft.gameplay import slot_rules
from dungeonscraft.ui.ui import HOTBAR_SLOTS, INV_ROWS, INV_COLS, EQUIP_SLOTS


class Inventory:
    """Owns the player's carried-item state (hotbar, main grid, equip
    slots, basic craft grid, drag state) and the click handler for the
    plain inventory screen. One instance lives on GamePanel for the
    whole session — constructed once in GamePanel.__init__, reset
    in-place (not reconstructed) by reset_for_new_game() on respawn/new
    seed, matching how GamePanel resets its other long-lived systems.
    """

    # How many cells the always-available basic crafting grid has
    # (2x2, distinct from the 3x3 grids crafting table/anvil use — see
    # this module's docstring for why those two stay in game_panel.py
    # rather than living here too).
    BASIC_CRAFT_SIZE = 2

    def __init__(self, ui, screen_size_fn: Callable[[], tuple[int, int]],
                 toss_callback: Callable[[str, int, float | None], None],
                 on_item_crafted: Callable[[str, int], None] | None = None,
                 on_offhand_removed: Callable[[str], None] | None = None,
                 on_offhand_equipped: Callable[[str, int | None], None] | None = None,
                 is_slot_locked: Callable[[int], bool] | None = None,
                 on_item_relocated: Callable[[int, int], None] | None = None,
                 on_slots_swapped: Callable[[int, int], None] | None = None,
                 get_tracked_seconds: Callable[[int], float | None] | None = None,
                 on_armor_removed: Callable[..., None] | None = None,
                 on_armor_equipped: Callable[[str, str, int | None], None] | None = None,
                 take_tracked_uses: Callable[[str | None, int | None, str], int | None] | None = None):
        """
        ui             — the UI instance, needed for the same slot-rect
                          geometry (hotbar_rects, inv_rects, equip_rects,
                          craft_basic_rects, craft_basic_output_rect,
                          inventory_panel_bounds) game_panel.py's other
                          click handlers already use for hit-testing.
        screen_size_fn  — () -> (width, height). A callable rather than
                          a fixed size because the window can resize;
                          this always reflects the CURRENT size at call
                          time, same as game_panel.py reading
                          self.screen.get_width()/get_height() fresh
                          on every click before this class existed.
        toss_callback   — (item_name, count, torch_seconds_remaining)
                          -> None. Called when clicking outside every
                          recognized slot while holding a dragged stack
                          (throw_dragging_to_ground, below) — the ONE
                          real-world side effect this class triggers
                          directly; everything else here is pure slot-
                          array bookkeeping. (The drop-item key is a
                          separate, similar-looking trigger that stays
                          entirely in game_panel.py rather than coming
                          through here, since it acts on a HOVERED slot
                          rather than whatever this class currently has
                          in self.dragging — see game_panel._perform_
                          drop_item.) torch_seconds_remaining is this
                          class's own answer, via get_tracked_seconds
                          below, to "was the specific thing being
                          thrown away a torch with real tracked burn-
                          down" — always None for anything else. Kept
                          as an injected callback rather than importing
                          item_drops/player state directly, so Inventory
                          doesn't need to know about the player's facing
                          direction, position, or the world's current
                          depth at all — game_panel.py's own
                          _toss_item_in_front already handles that, this
                          class just calls it.
        get_tracked_seconds — (slot_idx) -> float | None, optional.
                          GamePanel's _torch_tracked_seconds, injected
                          the same way is_slot_locked is and for the
                          same reason: this class has no access to
                          GamePanel's durability-tracking dicts of its
                          own. Consulted only in throw_dragging_to_ground,
                          against self.drag_src, to decide what value to
                          pass as toss_callback's own third argument
                          above. Optional/defaults to always returning
                          None, so a torch thrown away without this
                          wired up just behaves as it always did —
                          ordinary, untracked.
        take_tracked_uses — (drag_src_area, drag_src, item_name) ->
                          int | None, optional. The tool/armor sibling
                          of get_tracked_seconds: the REMAINING DURABILITY
                          of the item currently being dragged (None if it
                          is undamaged), removed from wherever GamePanel
                          has it recorded. Consulted only in
                          throw_dragging_to_ground, and passed on as
                          toss_callback's optional FOURTH argument (only
                          when there is wear to pass) so a worn pickaxe
                          or helmet thrown out of the window keeps its
                          wear on the ground instead of coming back
                          repaired. Optional/defaults to always None.
        on_armor_removed — (slot_name, item_name[, incoming_source_slot])
                          -> None, optional.
                          The armor equivalent of on_offhand_removed,
                          for exactly the same reason — called the
                          instant a piece is picked up OUT of any of
                          the four armor slots (slot_name is whichever
                          one: "helmet"/"chestplate"/"leggings"/
                          "boots"), before it becomes an ordinary
                          draggable stack, so GamePanel can bank
                          whatever durability that SPECIFIC piece had
                          left. Unlike a torch, an unequipped armor
                          piece is never at risk of silently merging
                          with anything (armor's own stack_limit_for
                          entry is always 1 — see crafting.ARMOR_POINTS'
                          membership check — so two armor slots can
                          never combine in the first place); this
                          exists purely so durability can follow the
                          piece across the equip/unequip boundary, not
                          to prevent a merge the way the torch version
                          also has to.
                          When it banks wear, the callback takes the
                          piece OFF the cursor and puts it straight into
                          an empty slot (exactly like the torch version
                          does) -- see game_panel._on_armor_removed.
                          `incoming_source_slot` is only passed when the
                          piece is being swapped out by dragging another
                          piece straight onto it: the slot that incoming
                          piece was dragged out of, which may still be
                          holding the incoming piece's own banked wear.
        on_armor_equipped — (slot_name, item_name, source_slot_idx) ->
                          None, optional. The armor equivalent of
                          on_offhand_equipped, called the instant a
                          piece is newly placed INTO any of the four
                          armor slots. source_slot_idx is self.drag_src
                          at that moment when it came from an ordinary
                          hotbar/grid slot (drag_src_area == "player"),
                          otherwise None — same meaning as on_offhand_
                          equipped's own parameter of the same name.
                          Both optional/default to no-ops, so armor
                          durability tracking is entirely opt-in the
                          same way every other durability feature here
                          is.
        on_item_crafted — (item_name, count) -> None, optional. Called
                          every time the basic 2x2 grid actually
                          produces a crafted item — all three ways that
                          can happen here (shift-click craft-all,
                          single click to cursor, merging into an
                          already-held stack). This exists so
                          game_panel._check_recipe_unlocks can fire for
                          a CRAFTED item, not just one picked up from
                          the ground/a chest/a kill — recipe-book
                          unlocks need to trigger on possessing an item
                          however it was obtained, and a plain click on
                          the output slot puts the result on the
                          cursor (self.dragging) rather than routing
                          through add_item, so that path was
                          previously invisible to any add_item-based
                          hook. Optional and defaulted to None (falling
                          back to a no-op) rather than required, so
                          this doesn't break Inventory for any other
                          caller/test that constructs one without
                          needing recipe-book awareness at all.
        on_offhand_removed — (item_name) -> None, optional. Called the
                          instant something is picked UP out of the
                          off-hand equip slot (see the "equip" area's
                          dragging-is-None branch below) — this class
                          has no idea whether the off-hand item being
                          removed is a torch with partial burn-down
                          durability or a completely fresh one, since
                          that state (_torch_offhand_seconds_remaining)
                          lives entirely on GamePanel, not here. This
                          callback exists so GamePanel can react at
                          exactly the right moment: if the torch being
                          removed was genuinely used, GamePanel needs
                          to stop it from ever silently re-merging into
                          a stack of untouched, fresh torches
                          elsewhere in the inventory (which
                          stack_limit_for/merge_stack would otherwise
                          do without complaint, since a torch's stack
                          limit is a pure function of its NAME, not
                          whether this specific one has been used) —
                          see game_panel._on_offhand_torch_removed for
                          the actual handling. Optional/defaults to a
                          no-op for the same reason on_item_crafted
                          does.
        on_offhand_equipped — (item_name, source_slot_idx) -> None,
                          optional. The mirror image of
                          on_offhand_removed: called the instant
                          something is newly PLACED into the off-hand
                          equip slot (both branches below where
                          self.equipped[slot_name] = name happens for
                          "offhand"). source_slot_idx is self.drag_src
                          at that exact moment when the item came from
                          an ordinary hotbar/grid slot (drag_src_area
                          == "player"), otherwise None (crafting
                          output, or the equip-slot swap branch).  This
                          exists so GamePanel can tell a genuinely
                          FRESH torch apart from one resuming a
                          partial burn-down — seeing only the item NAME
                          "torch" here is not enough for that, since
                          every torch shares the same name regardless
                          of how much burn time it has left; GamePanel
                          cross-references source_slot_idx against its
                          own slot-keyed durability tracking to decide
                          (see game_panel._on_offhand_torch_equipped).
                          Optional/defaults to a no-op for the same
                          reason on_item_crafted does.
        is_slot_locked  — (slot_idx) -> bool, optional, checked ONLY
                          in the hotbar/main-grid ("player" area)
                          click handling below — deliberately NOT
                          consulted by the "craft" 2x2 grid's own
                          merge logic, or by game_panel's separate
                          chest-interaction handler, both of which
                          keep their pre-existing plain-merge
                          behaviour. True means: whatever is CURRENTLY
                          in that absolute slot index must never be
                          combined into another stack, and must only
                          ever move as a single, indivisible unit.
                          Exists for a torch with tracked, partial
                          burn-down (see game_panel._is_torch_slot_
                          locked) — merging it into a stack of fresh
                          torches would silently erase the one thing
                          that made it worth tracking: which physical
                          torch is the worn one. Checked at every
                          "player" area merge decision (LMB place, RMB
                          place-one, shift-click quick-move) against
                          BOTH the destination slot and whatever slot
                          the currently-dragged item last definitely
                          came from — see _blocks_merge. A merge that
                          would otherwise happen is refused entirely
                          (nothing moves, same as a full-stack
                          rejection) rather than attempted partially.
                          Optional/defaults to always False, so this
                          stays fully backward compatible with any
                          caller that doesn't lock anything.
        on_item_relocated — (old_slot_idx, new_slot_idx) -> None,
                          optional. Fired whenever the "player" area
                          click handling moves an item WHOLE — full
                          count, no merge, no split — from one
                          absolute slot index to another via a plain
                          place into an EMPTY slot. Fired for every
                          such move, locked or not — cheap for the
                          caller to no-op on anything it isn't
                          tracking, and simpler than this class trying
                          to pre-filter by is_slot_locked itself, which
                          would just duplicate that same check. This
                          is what lets a used torch's tracked burn-down
                          FOLLOW it when the player reorganizes their
                          inventory by ordinary dragging, rather than
                          silently reading as fresh the moment it
                          lands in a new slot. Not fired for a merge
                          (the two stacks' identities have already
                          become ambiguous the moment they combine —
                          see is_slot_locked above, which exists
                          precisely to stop that from happening to a
                          locked item in the first place), a split
                          (the remainder staying behind is,
                          deliberately, not the same claim of identity
                          as a full move), or a SWAP — see
                          on_slots_swapped just below for why that
                          one needs its own callback rather than two
                          calls to this one. Optional/defaults to a
                          no-op.
        on_slots_swapped — (idx_a, idx_b) -> None, optional. Fired
                          once for the "different item, swap places"
                          branch — covering BOTH directions of the
                          swap in a single call, deliberately NOT as
                          two separate on_item_relocated calls. Two
                          sequential calls would be wrong rather than
                          just redundant: the second call's "what was
                          at this index" would see the FIRST call's
                          own output landing at the shared index,
                          rather than the genuine pre-swap content —
                          silently moving a tracked torch straight
                          back to where it started. A single call
                          covering both sides at once lets the
                          receiver read BOTH sides before writing
                          either, which is the only way to get a true
                          swap right. Optional/defaults to a no-op.
        """
        self.ui = ui
        self._screen_size_fn = screen_size_fn
        self._toss_callback = toss_callback
        self._take_tracked_uses = take_tracked_uses or (lambda area, src, name: None)
        self._on_item_crafted = on_item_crafted or (lambda name, count: None)
        self._on_offhand_removed = on_offhand_removed or (lambda name, source_slot=None: None)
        self._on_offhand_equipped = on_offhand_equipped or (lambda name, slot_idx: None)
        self._is_slot_locked = is_slot_locked or (lambda slot_idx: False)
        self._on_item_relocated = on_item_relocated or (lambda old_idx, new_idx: None)
        self._on_slots_swapped = on_slots_swapped or (lambda idx_a, idx_b: None)
        self._get_tracked_seconds = get_tracked_seconds or (lambda slot_idx: None)
        self._on_armor_removed = on_armor_removed or (
            lambda slot_name, item_name, incoming_source_slot=None: None)
        self._on_armor_equipped = on_armor_equipped or (lambda slot_name, item_name, source_slot: None)

        total_slots = HOTBAR_SLOTS + INV_ROWS * INV_COLS
        self.slots: list[tuple[str, int] | None] = [None] * total_slots
        self.equipped: dict[str, str | None] = {
            "helmet": None, "chestplate": None, "leggings": None, "boots": None,
            "offhand": None,
        }
        self.inventory: dict[str, int] = {}   # legacy name->count mirror, see add_item's docstring
        self.selected_slot: int = 0
        self.craft_grid_basic: list = [None] * (self.BASIC_CRAFT_SIZE * self.BASIC_CRAFT_SIZE)

        # Drag state — what's currently picked up mid-click, and where
        # it came from (so a type-mismatched drop can swap it back).
        self.dragging: tuple[str, int] | None = None
        self.drag_src: int | None = None
        self.drag_src_area: str | None = None

    def reset_for_new_game(self):
        """Full wipe back to a fresh, empty state — called from
        GamePanel on new_seed_restart/respawn_after_death, same moments
        that used to do `self._slots = [None] * total` etc. directly.
        Resets in place (not a new Inventory instance) so anything
        holding a reference to this object — there currently isn't
        anything outside GamePanel, but the pattern matches every other
        long-lived system in this codebase — doesn't need to know a
        reset happened."""
        total_slots = HOTBAR_SLOTS + INV_ROWS * INV_COLS
        self.slots = [None] * total_slots
        self.equipped = {k: None for k in self.equipped}
        self.inventory = {}
        self.selected_slot = 0
        self.craft_grid_basic = [None] * (self.BASIC_CRAFT_SIZE * self.BASIC_CRAFT_SIZE)
        self.dragging = None
        self.drag_src = None
        self.drag_src_area = None

        # Drag-paint state (see start_drag_paint/handle_drag_motion/
        # end_drag_paint below) — _drag_button is which mouse button
        # (1 or 3) is currently drag-painting, or None if no drag-paint
        # is active; _drag_visited is the set of (area, idx) slots
        # already painted THIS drag, so re-crossing the same slot
        # doesn't paint it twice.
        self._drag_button: int | None = None
        self._drag_visited: set = set()

    # ------------------------------------------------------------------
    # Pure stacking helpers
    # ------------------------------------------------------------------

    @staticmethod
    def stack_cap(name: str) -> int:
        return crafting.stack_limit_for(name)

    @staticmethod
    def merge_stack(target, name: str, cnt: int):
        """
        Merge `cnt` of `name` (the item currently held/dragged) onto
        `target` (whatever's already in the destination slot, or None),
        respecting stack_cap so tools/armor never combine past 1 and
        regular items never exceed 64.

        Returns (new_target, leftover_in_hand):
          - new_target: what the destination slot should become
          - leftover_in_hand: how much of `name` is still being dragged
            after the merge (0 if it all fit)

        Same semantics as a real Minecraft stack merge: if the slot is
        already full, or already holds a different item, nothing moves
        and the full `cnt` stays in hand — callers that need "reject
        entirely on a type mismatch" should check target[0] == name
        themselves before calling this (this helper assumes the caller
        already decided merging is the right move, e.g. same-name or
        empty-slot cases).
        """
        cap = crafting.stack_limit_for(name)
        if target is None:
            take = min(cap, cnt)
            new_target = (name, take) if take > 0 else None
            return new_target, cnt - take
        existing_name, existing_cnt = target
        if existing_name != name:
            return target, cnt
        space = cap - existing_cnt
        if space <= 0:
            return target, cnt
        take = min(space, cnt)
        return (name, existing_cnt + take), cnt - take

    def _blocks_merge(self, dest_idx: int) -> bool:
        """
        True if a same-name merge INTO absolute slot `dest_idx` should
        be refused outright rather than attempted — used only by the
        "player" area's three merge sites (LMB place, RMB place-one,
        shift-click quick-move; see is_slot_locked's own docstring in
        __init__ for why the "craft" grid and chest interactions don't
        consult this at all).

        Checks BOTH sides of the merge, since either one being locked
        is equally a reason to refuse combining them:

          - dest_idx itself: the slot already sitting there might be
            the locked one, about to have ordinary items merged ONTO
            it (e.g. dropping fresh torches onto a used one).

          - self.drag_src, when self.drag_src_area == "player": the
            slot self.dragging was last definitely picked up from —
            it might BE the locked item, about to be merged INTO an
            ordinary stack elsewhere (e.g. dragging a used torch onto
            a fresh stack). Reading is_slot_locked(self.drag_src)
            while genuinely mid-drag still gives the right answer for
            the item in hand — see _torch_entry_is_stale's own
            "currently on the cursor" exemption in game_panel.py,
            which this indirectly relies on.

        Not consulted at all when dest_idx is empty (nothing there to
        conflict with — merge_stack degenerates to plain placement in
        that case, which is always allowed; see the on_item_relocated
        docstring instead for that case).
        """
        if self._is_slot_locked(dest_idx):
            return True
        if self.drag_src_area == "player" and self.drag_src is not None:
            return self._is_slot_locked(self.drag_src)
        return False

    def add_item(self, name: str, count: int = 1) -> int:
        """
        Add count of item to inventory, respecting per-item stack limits
        (stack_cap — tools/armor cap at 1, everything else at 64,
        Minecraft-style). Fills existing same-item slots up to the cap
        first (splitting across several if one slot alone can't hold it
        all), then empty hotbar slots, then empty main-grid slots — each
        new slot also capped, so a single add_item call correctly
        spreads a big count across as many slots as it needs. Also
        keeps self.inventory (the legacy name->count dict some external
        code — debug_overlay.py, save_manager.py — still reads) in sync.

        A slot is_slot_locked reports True for (see its own docstring)
        is skipped during the "fill existing same-name slots" phase —
        treated exactly as if it were already full — so this can never
        silently merge new stock into a torch with tracked, partial
        burn-down. This is the single most important place that check
        applies: unlike the hotbar/grid click handling in handle_click
        below, THIS method is how almost everything actually enters the
        inventory — picking a dropped item up off the ground, monster
        loot, a block breaking, a crafting result, a chest's shift-move
        into the player's inventory (see game_panel._add_item's own
        docstring for the full list of callers) — so a used torch
        merging back to "fresh" the next time the player simply picked
        up another torch from mining or a chest, with no drag-and-drop
        involved at all, was both the easiest way to hit the bug this
        exists to prevent and the easiest to miss guarding.

        Returns how many of `count` did NOT fit (0 means everything was
        added). Callers that hand off a physical object once this
        succeeds — a ground-item drop, a chest slot being emptied, etc. —
        should check this and put the leftover back rather than assume
        success, otherwise a full inventory silently destroys items.
        """
        remaining = count
        total = HOTBAR_SLOTS + INV_ROWS * INV_COLS
        cap = crafting.stack_limit_for(name)

        for i in range(total):
            if remaining <= 0:
                break
            if self.slots[i] and self.slots[i][0] == name and not self._is_slot_locked(i):
                n, c = self.slots[i]
                space = cap - c
                if space <= 0:
                    continue
                take = min(space, remaining)
                self.slots[i] = (n, c + take)
                remaining -= take

        if remaining > 0:
            for i in range(total):
                if remaining <= 0:
                    break
                if self.slots[i] is None:
                    take = min(cap, remaining)
                    self.slots[i] = (name, take)
                    remaining -= take

        total_count = sum(s[1] for s in self.slots if s and s[0] == name)
        if total_count > 0:
            self.inventory[name] = total_count
        else:
            self.inventory.pop(name, None)

        return remaining

    def add_item_to_empty_slot_only(self, name: str, count: int = 1) -> tuple[int, int | None]:
        """
        Same idea as add_item, but SKIPS the merge-into-existing-same-
        name-slots step entirely — this only ever places into a
        genuinely EMPTY slot, never into one already holding the same
        item name, however much room that slot has left.

        Exists specifically for a used, partially-worn torch being
        removed from the off-hand slot (see game_panel.
        _on_offhand_torch_removed) — that torch's remaining burn time
        is tracked entirely by GamePanel, completely invisible to this
        class's own plain (item_name, count) slot representation (see
        this project's durability system's own documented limitation:
        nothing here has real per-item identity). If it were handed to
        the ordinary add_item, it would happily merge into any
        existing stack of fresh "torch" entries, silently discarding
        which one was actually used — merge_stack/add_item have no way
        to know or care that this particular unit is "different" from
        an untouched one, since stacking only ever compares item
        NAMES. Routing it through THIS method instead guarantees it
        always lands in its own separate slot, with nothing to merge
        into by construction, however inconvenient that is compared to
        a normal item (a real cost, but the only reliable one given
        this project doesn't track per-item identity anywhere).

        Not a general-purpose "no-stack items" primitive — ordinary
        items should still use add_item and merge normally; this
        exists for the one specific case just described.

        Returns (leftover, slot_idx):
          - leftover: how many of `count` did NOT fit (0 means
            everything was placed) — same meaning as add_item's return.
          - slot_idx: the LAST empty slot index anything was actually
            placed into, or None if nothing fit anywhere. The only
            current caller always passes count=1, so this is simply
            "the one slot used" (or None) — for a larger count spread
            across several empty slots, only the final one touched is
            reported, which is why this isn't offered as a general
            multi-slot primitive. GamePanel uses this to attach the
            torch's just-removed remaining burn time to the exact slot
            it physically landed in (see _on_offhand_torch_removed),
            the same way _tool_uses_remaining is keyed by slot.
        """
        remaining = count
        total = HOTBAR_SLOTS + INV_ROWS * INV_COLS
        cap = crafting.stack_limit_for(name)
        placed_slot_idx: int | None = None

        for i in range(total):
            if remaining <= 0:
                break
            if self.slots[i] is None:
                take = min(cap, remaining)
                self.slots[i] = (name, take)
                remaining -= take
                placed_slot_idx = i

        total_count = sum(s[1] for s in self.slots if s and s[0] == name)
        if total_count > 0:
            self.inventory[name] = total_count
        else:
            self.inventory.pop(name, None)

        return remaining, placed_slot_idx

    def remove_item_from_slot(self, slot_idx: int, count: int = 1):
        """Remove count from a specific slot; clear slot if empty."""
        if self.slots[slot_idx] is None:
            return
        name, c = self.slots[slot_idx]
        c -= count
        if c <= 0:
            self.slots[slot_idx] = None
        else:
            self.slots[slot_idx] = (name, c)
        total_count = sum(s[1] for s in self.slots if s and s[0] == name)
        if total_count > 0:
            self.inventory[name] = total_count
        else:
            self.inventory.pop(name, None)

    def count_item(self, name: str) -> int:
        """Total count of `name` across every slot (hotbar + main grid
        combined — self.slots is one flat list spanning both, see
        __init__). Used by the recipe book to decide whether a recipe
        is currently craftable (grey out vs. highlighted) without
        actually touching anything — a read-only query, unlike
        remove_items_by_name below."""
        return sum(s[1] for s in self.slots if s and s[0] == name)

    def remove_items_by_name(self, name: str, count: int) -> int:
        """
        Remove up to `count` of `name` from ANY slot(s) that hold it —
        unlike remove_item_from_slot, this isn't tied to one specific
        slot index, since the recipe book needs to pull "however many
        planks the player has, wherever they happen to be sitting in
        the hotbar or main grid" rather than from one particular slot
        the way a drag-and-drop click always is.

        Returns how many were ACTUALLY removed (0 to count) — if the
        player has fewer than `count`, this removes whatever exists and
        returns that smaller number rather than raising or silently
        going negative; the caller (game_panel._apply_book_recipe_to_
        grid) is expected to check this against what it asked for
        before treating the removal as having fully succeeded, same
        "caller checks the return value" contract as add_item's
        leftover count.
        """
        remaining = count
        for i, slot in enumerate(self.slots):
            if remaining <= 0:
                break
            if slot is None or slot[0] != name:
                continue
            n, c = slot
            take = min(c, remaining)
            new_c = c - take
            self.slots[i] = (n, new_c) if new_c > 0 else None
            remaining -= take
        removed = count - remaining
        total_count = sum(s[1] for s in self.slots if s and s[0] == name)
        if total_count > 0:
            self.inventory[name] = total_count
        else:
            self.inventory.pop(name, None)
        return removed

    def sync_slots_to_inv(self):
        """Rebuild the legacy self.inventory dict from self.slots."""
        inv: dict[str, int] = {}
        for s in self.slots:
            if s:
                name, cnt = s
                inv[name] = inv.get(name, 0) + cnt
        self.inventory = inv

    def hotbar_list(self) -> list:
        """Return the 9-slot hotbar portion of slots."""
        return list(self.slots[:HOTBAR_SLOTS])

    def inv_grid_list(self) -> list:
        """Return the main-grid portion of slots."""
        return list(self.slots[HOTBAR_SLOTS:HOTBAR_SLOTS + INV_ROWS * INV_COLS])

    def held_item_name(self) -> str | None:
        """Return the item name in the currently selected hotbar slot,
        or None."""
        if self.selected_slot >= len(self.slots):
            return None
        slot = self.slots[self.selected_slot]
        return slot[0] if slot else None

    # ------------------------------------------------------------------
    # Drag-state actions
    # ------------------------------------------------------------------

    def throw_dragging_to_ground(self):
        """Clicking outside every recognized slot while holding a
        dragged stack THROWS the whole stack onto the ground in front
        of the player — same as clicking outside the inventory window
        in Minecraft — instead of quietly returning it to wherever it
        came from. No-op if nothing is currently being dragged.

        Checks get_tracked_seconds against self.drag_src BEFORE any of
        the three fields below are cleared, so a torch with real
        tracked burn-down (always exactly count 1 when that's true —
        see is_slot_locked's own docstring) hands that value to
        toss_callback's third argument instead of silently coming back
        fresh the next time it's dug back up or picked back off the
        ground — see game_panel._placed_torch_seconds_remaining's own
        comment for the fuller picture this is one piece of. None for
        anything else, exactly as before this existed."""
        if self.dragging is None:
            return
        name, count = self.dragging
        secs = (self._get_tracked_seconds(self.drag_src)
                if self.drag_src_area == "player" and self.drag_src is not None else None)
        uses = self._take_tracked_uses(self.drag_src_area, self.drag_src, name)
        if uses is None:
            self._toss_callback(name, count, secs)
        else:
            self._toss_callback(name, count, secs, uses)   # a worn tool/armor piece keeps its wear
        self.dragging = None
        self.drag_src = None
        self.drag_src_area = None

    def close_inventory(self):
        """
        Return whatever's mid-drag and whatever's sitting in the basic
        craft grid back to the player's own slots — called when the
        plain inventory screen closes, so nothing silently vanishes or
        stays stuck across a close/reopen.

        Deliberately does NOT touch any "is a panel open" flag —
        game_panel.py owns inventory_open (alongside chest_open,
        furnace_open, etc., all panel-visibility flags for the whole
        session, not just this one screen) and clears it itself right
        after calling this, matching how every other panel's close
        method already works.
        """
        if self.dragging is not None:
            self.add_item(self.dragging[0], self.dragging[1])
            self.dragging = None
            self.drag_src = None
            self.drag_src_area = None
        for i, slot in enumerate(self.craft_grid_basic):
            if slot is not None:
                self.add_item(slot[0], slot[1])
                self.craft_grid_basic[i] = None

    # ------------------------------------------------------------------
    # Drag-painting (Minecraft's click-and-drag-across-slots mechanic)
    # ------------------------------------------------------------------
    #
    # Real Minecraft: holding LMB while dragging across multiple slots
    # evenly redistributes the held stack across every slot the cursor
    # crosses; holding RMB while dragging places exactly ONE item into
    # each new slot crossed, skipping any slot already visited this
    # same drag, stopping once the stack runs out. This project
    # implements the RMB behavior exactly as described. For LMB, doing
    # a live, continuously-recalculated even split as MORE slots join
    # the drag (which is what real Minecraft actually does — the split
    # changes retroactively as you drag over one more slot) is
    # meaningfully more complex and fragile to get exactly right than
    # the RMB case; this instead reuses the same "one item per newly
    # entered slot" mechanic for LMB too, which is a deliberate
    # simplification, not the literal even-split algorithm. It still
    # gets multiple slots filled in one drag, just not with a perfectly
    # recalculated even count per slot.

    def start_drag_paint(self, button: int):
        """Called on MOUSEBUTTONDOWN when a drag COULD be starting —
        specifically, only when self.dragging is already non-None (you
        can only drag-paint items you're already holding; the very
        first click that PICKS UP the stack is handled by handle_click
        as normal, same as real Minecraft — drag-painting only begins
        once something is already on the cursor). Resets the
        per-drag visited-slots memory so the new drag starts clean."""
        if self.dragging is not None and button in (1, 3):
            self._drag_button = button
            self._drag_visited = set()
        else:
            self._drag_button = None
            self._drag_visited = set()

    def end_drag_paint(self):
        """Called on MOUSEBUTTONUP for whichever button was drag-
        painting — clears the drag-button memory so MOUSEMOTION stops
        trying to paint once the button is released. Deliberately does
        NOT touch self.dragging itself (whatever's left on the cursor
        after painting stays on the cursor, exactly like releasing a
        real Minecraft drag leaves any remainder on your cursor)."""
        self._drag_button = None
        self._drag_visited = set()

    def handle_drag_motion(self, mouse_pos: tuple):
        """
        Called on every MOUSEMOTION while a drag-paint is active (see
        start_drag_paint). Identifies which slot (if any) the cursor is
        now over, and — if that exact slot hasn't already been painted
        during THIS drag — places one item into it via the same
        merge_stack-based rules the single-click RMB-place-one path
        already uses (see handle_click's "craft"/"player" RMB
        branches), so drag-painting can never do anything a single RMB
        click couldn't already do on its own; it's just doing several
        of them automatically as the cursor moves.

        Only "player" (hotbar + main grid) and "craft" (the basic 2x2
        grid) areas participate — matching real Minecraft, you can't
        drag-paint into an equip slot or an output slot either; those
        aren't "spread items across many slots" targets.
        """
        if self._drag_button is None or self.dragging is None:
            return

        sw, sh = self._screen_size_fn()
        inv_rects = self.ui.inv_rects(sw, sh)
        hb_rects  = self.ui.hotbar_rects(sw, sh)
        cg_rects  = self.ui.craft_basic_rects(sw, sh)

        all_rects = (
            [(r, "player", HOTBAR_SLOTS + i) for i, r in enumerate(inv_rects)] +
            [(r, "player", i)                for i, r in enumerate(hb_rects)]  +
            [(r, "craft",  i)                for i, r in enumerate(cg_rects)]
        )

        for rect, area, idx in all_rects:
            if rect.collidepoint(mouse_pos):
                key = (area, idx)
                if key in self._drag_visited:
                    return   # already painted this slot this drag
                self._drag_visited.add(key)
                self._place_one_during_drag(area, idx)
                return

    def _place_one_during_drag(self, area: str, idx: int):
        """The actual "put exactly one held item into this slot"
        operation, factored out of handle_click's existing RMB-place-
        one branches so drag-painting and a plain single RMB click use
        the exact same rule rather than two copies that could drift
        apart. Rejects (does nothing) if the slot holds a different
        item at its stack cap already, same as a single RMB click
        already does.

        For "player" area specifically, ALSO rejects a same-name merge
        that _blocks_merge refuses — same rule and same reasoning as
        handle_click's own RMB branch (see is_slot_locked's docstring
        in __init__): without this, drag-painting was a way to merge a
        locked, partially-burned torch into a stack of fresh ones (or
        the reverse) that completely bypassed the single-click guard,
        since this method has always been its own separate code path
        rather than something handle_click calls into. Not checked for
        "craft" — that 2x2 grid is never durability-tracked in the
        first place (see is_slot_locked's own docstring), so there is
        nothing there for a merge to corrupt.

        Also carries a torch's tracked burn-down along when painting
        places it whole into a previously EMPTY "player" slot — the
        same relocation on_item_relocated already provides for
        handle_click's own RMB branch, needed here for the same reason
        the merge guard is: this method never went through
        handle_click, so it never got that for free either.
        """
        if self.dragging is None:
            return
        name, cnt = self.dragging
        grid = self.craft_grid_basic if area == "craft" else self.slots
        target = grid[idx]
        if target is not None and target[0] != name:
            return   # different item already there — reject, same as single-click RMB
        if target is not None and area == "player" and self._blocks_merge(idx):
            return   # locked on one side or the other — refuse
        was_empty = target is None
        prior_src = (self.drag_src if area == "player"
                     and self.drag_src_area == "player" else None)
        new_target, unplaced = self.merge_stack(target, name, 1)
        if unplaced != 0:
            return   # slot at cap — reject
        grid[idx] = new_target
        remaining = cnt - 1
        if remaining <= 0:
            if area == "player" and was_empty and prior_src is not None:
                self._on_item_relocated(prior_src, idx)
            self.dragging      = None
            self.drag_src      = None
            self.drag_src_area = None
            self._drag_button  = None   # nothing left to paint with —
                                        # end the drag early rather than
                                        # waiting for MOUSEBUTTONUP,
                                        # matching how a real Minecraft
                                        # drag also stops the instant
                                        # the stack is exhausted
        else:
            self.dragging = (name, remaining)
        self.sync_slots_to_inv()

    # ------------------------------------------------------------------
    # Minecraft-style quick-move (shift-click) helpers
    # ------------------------------------------------------------------
    #
    # The pure rules live in slot_rules.py (a port of Minecraft's
    # moveItemStackTo); these methods just aim them at THIS inventory's
    # slot list and honour the project's own bookkeeping (a slot that
    # is_slot_locked reports True for is never merged into, and a whole
    # item landing in a new slot fires on_item_relocated so its wear
    # follows it). They are public on purpose: GamePanel's chest, crafting
    # table, anvil and furnace screens call them too, so EVERY screen sends
    # a shift-clicked stack to the same place Minecraft would.

    def menu_order(self) -> list[int]:
        """Player slot indices in Minecraft's container-menu order: the main
        grid (top-left -> bottom-right) first, THEN the hotbar. Pass
        reverse=True to slot_rules to walk it backwards, i.e. hotbar
        right -> left, then main grid bottom-right -> top-left."""
        return (list(range(HOTBAR_SLOTS, HOTBAR_SLOTS + INV_ROWS * INV_COLS))
                + list(range(HOTBAR_SLOTS)))

    def deliver_to_player(self, name: str, count: int, *,
                          reverse: bool = False, allow_merge: bool = True):
        """Put `count` x `name` into the player's slots the way Minecraft's
        shift-click does (top up matching stacks, then fill empty slots).

          reverse=False  main grid first, then hotbar   (crafting grid / furnace -> inventory)
          reverse=True   hotbar right->left, then main  (chest / crafting result -> inventory)
          allow_merge=False  only ever use EMPTY slots (a worn tool or a
                             burned-down torch must keep a slot of its own)

        Returns (leftover, touched): how many did NOT fit, and the
        [(slot_index, "merge" | "place")] writes made, so a caller moving a
        worn item can record its wear on the slot it landed in. Never
        deletes anything: what doesn't fit is simply reported as leftover.
        """
        cap = crafting.stack_limit_for(name)
        if allow_merge:
            merge_ok = lambda i: not self._is_slot_locked(i)
        else:
            merge_ok = lambda i: False
        leftover, touched = slot_rules.move_item_stack_to(
            self.slots, self.menu_order(), name, count, cap,
            reverse=reverse, can_merge=merge_ok)
        self.sync_slots_to_inv()
        return leftover, touched

    def can_deliver_to_player(self, name: str, count: int) -> bool:
        """True if ALL of `count` x `name` would fit in the player's slots."""
        return slot_rules.can_fit(
            self.slots, self.menu_order(), name, count,
            crafting.stack_limit_for(name),
            can_merge=lambda i: not self._is_slot_locked(i))

    def shift_craft_all(self, grid: list, size: int, recipes: list, on_crafted=None) -> int:
        """Shift-click on a crafting RESULT slot: keep crafting and send every
        batch straight to the player's inventory (hotbar right->left first,
        like Minecraft), until the ingredients run out OR the next batch
        would not fit. Stopping on "doesn't fit" is deliberate: the old loop
        kept consuming ingredients after the inventory was full, so the
        crafted items simply vanished. Returns how many crafts were done."""
        done = 0
        while done < 4096:                       # hard stop, can never spin forever
            preview = crafting.craft_preview(grid, size, recipes)
            if preview is None:
                break
            name, n = preview
            if not self.can_deliver_to_player(name, n):
                break
            result = crafting.craft_consume(grid, size, recipes)
            if result is None:
                break
            self.deliver_to_player(result[0], result[1], reverse=True)
            if on_crafted is not None:
                on_crafted(*result)
            done += 1
        return done

    def quick_move_hotbar_main(self, clicked_idx: int) -> None:
        """Shift-click on a player slot with nothing else to aim at: hotbar ->
        main grid, or main grid -> hotbar (Minecraft's own rule). Tops up
        matching stacks first, then fills empty slots. A slot that is_slot_
        locked reports True for is never merged into (and a locked item never
        merges into anything), so a used torch can't be silently refreshed."""
        item = self.slots[clicked_idx]
        if item is None:
            return
        name, cnt = item
        in_hotbar = clicked_idx < HOTBAR_SLOTS
        dest = (list(range(HOTBAR_SLOTS, HOTBAR_SLOTS + INV_ROWS * INV_COLS))
                if in_hotbar else list(range(HOTBAR_SLOTS)))
        src_locked = self._is_slot_locked(clicked_idx)
        remaining, touched = slot_rules.move_item_stack_to(
            self.slots, dest, name, cnt, self.stack_cap(name),
            can_merge=lambda i: (not src_locked) and (not self._is_slot_locked(i)))
        if remaining <= 0:
            self.slots[clicked_idx] = None
            # One whole item landing alone in an empty slot is a relocation:
            # carry its tracked wear / burn-down to the new slot.
            if len(touched) == 1 and touched[0][1] == "place":
                self._on_item_relocated(clicked_idx, touched[0][0])
        elif remaining < cnt:
            self.slots[clicked_idx] = (name, remaining)
        self.sync_slots_to_inv()

    # ------------------------------------------------------------------
    # Click handling — the plain inventory/hotbar/equip/basic-craft screen
    # ------------------------------------------------------------------

    def handle_click(self, mouse_pos: tuple, button: int, shifted: bool):
        """
        Minecraft-style inventory interaction:
          LMB        — pick up whole stack / place held stack / swap
          RMB (idle) — pick up the LARGER HALF of the stack (5 -> 3,
                       leaving 2; a single item is taken whole)
          RMB (held) — place exactly ONE item into a matching/empty slot;
                       onto a DIFFERENT item it swaps, like LMB
          Shift+click — quick move, Minecraft's rules: armor -> its armor
                       slot, otherwise hotbar<->main grid; craft-grid cell
                       -> inventory (main grid first); result slot -> crafts
                       everything that fits, filling the hotbar right->left
                       first; an equipped armor piece -> inventory
        Handles the 5 equip slots (4 armor + off-hand) and the
        always-available 2x2 crafting grid + its output slot, both
        shown on this screen, alongside the hotbar/main-grid slots.

        `shifted` is passed in rather than read here via
        pygame.key.get_mods() — keeps this class from needing to import
        pygame for anything beyond what ui.py's rect helpers already
        require, and matches how mouse_pos/button are already passed
        in rather than read internally.
        """
        sw, sh = self._screen_size_fn()

        inv_rects = self.ui.inv_rects(sw, sh)
        hb_rects  = self.ui.hotbar_rects(sw, sh)
        eq_rects  = self.ui.equip_rects(sw, sh)
        cg_rects  = self.ui.craft_basic_rects(sw, sh)
        out_rect  = self.ui.craft_basic_output_rect(sw, sh)

        all_rects = (
            [(r, "player", HOTBAR_SLOTS + i) for i, r in enumerate(inv_rects)] +
            [(r, "player", i)                for i, r in enumerate(hb_rects)]  +
            [(r, "equip",  i)                for i, r in enumerate(eq_rects)]  +
            [(r, "craft",  i)                for i, r in enumerate(cg_rects)]  +
            [(out_rect, "output", 0)]
        )

        area = None
        clicked_idx = None
        for rect, a, idx in all_rects:
            if rect.collidepoint(mouse_pos):
                area, clicked_idx = a, idx
                break

        # ── Click outside everything → throw the dragged stack onto the ground ──
        # Only treat this as "outside the window" if the click missed the
        # WHOLE inventory UI (all panel backgrounds), not just individual
        # slots — clicking the gap between the main panel and the hotbar,
        # or any other empty space inside the panels, does nothing instead
        # of dropping the held stack, matching real Minecraft.
        if area is None:
            if not self.ui.inventory_panel_bounds(sw, sh).collidepoint(mouse_pos):
                self.throw_dragging_to_ground()
            return

        # ── Output slot: take/craft from the basic 2x2 grid ───────────
        # Minecraft: shift-click crafts as many as it can and sends every
        # batch straight to the inventory; a plain click (either button)
        # takes ONE craft onto the cursor, or adds it to a matching stack
        # already on the cursor -- but only when the combined stack still
        # fits (otherwise nothing is crafted, nothing is lost).
        if area == "output":
            from dungeonscraft.gameplay.crafting import CRAFTING_RECIPES_BASIC
            if shifted:
                self.shift_craft_all(self.craft_grid_basic, self.BASIC_CRAFT_SIZE,
                                     CRAFTING_RECIPES_BASIC, self._on_item_crafted)
            elif self.dragging is None:
                result = crafting.craft_consume(self.craft_grid_basic,
                                                 self.BASIC_CRAFT_SIZE,
                                                 CRAFTING_RECIPES_BASIC)
                if result:
                    self.dragging      = result
                    self.drag_src      = None
                    self.drag_src_area = None
                    self._on_item_crafted(*result)
            else:
                name, cnt = self.dragging
                preview = crafting.craft_preview(self.craft_grid_basic,
                                                 self.BASIC_CRAFT_SIZE,
                                                 CRAFTING_RECIPES_BASIC)
                if (preview and preview[0] == name
                        and cnt + preview[1] <= self.stack_cap(name)):
                    result = crafting.craft_consume(self.craft_grid_basic,
                                                     self.BASIC_CRAFT_SIZE,
                                                     CRAFTING_RECIPES_BASIC)
                    if result:
                        self.dragging = (name, cnt + result[1])
                        # Unlock check fires for the FULL crafted amount.
                        self._on_item_crafted(name, result[1])
            self.sync_slots_to_inv()
            return

        # ── Equip slots (armor + off-hand): only accept matching item type ──
        if area == "equip":
            slot_name = EQUIP_SLOTS[clicked_idx]
            if self.dragging is None:
                current = self.equipped.get(slot_name)
                if current:
                    self.dragging      = (current, 1)
                    self.drag_src      = clicked_idx
                    self.drag_src_area = "equip"
                    self.equipped[slot_name] = None
                    if slot_name == "offhand":
                        # See on_offhand_removed's own docstring above
                        # — this is the ONE moment GamePanel can react
                        # to a torch leaving the off-hand slot, before
                        # it becomes an ordinary draggable stack that
                        # could otherwise silently merge into a fresh
                        # torch stack elsewhere.
                        self._on_offhand_removed(current)
                    elif slot_name in crafting.ARMOR_SLOTS:
                        self._on_armor_removed(slot_name, current)
                    # Shift-click on a worn armor piece: Minecraft sends it
                    # straight to the inventory. The pick-up above ran first
                    # (so a damaged piece has already banked its wear into a
                    # slot of its own and left the cursor). Only a fresh piece
                    # is still on the cursor here -- hand that one over, or
                    # put it back on the body if there is no room.
                    if (shifted and slot_name in crafting.ARMOR_SLOTS
                            and self.dragging == (current, 1)
                            and self.drag_src_area == "equip"):
                        leftover, _ = self.deliver_to_player(current, 1, allow_merge=False)
                        if leftover == 0:
                            self.dragging      = None
                            self.drag_src      = None
                            self.drag_src_area = None
                        else:
                            self.equipped[slot_name] = current   # no room: stays equipped
                            self.dragging      = None
                            self.drag_src      = None
                            self.drag_src_area = None
            else:
                name, cnt = self.dragging
                # Off-hand validates against is_offhand_item (currently
                # just "torch") rather than armor_slot_for_item — same
                # slot mechanics (pick up / place / swap below all still
                # apply identically), just a different "is this thing
                # allowed here" rule, since a torch isn't armor and
                # armor_slot_for_item would never match it anyway.
                valid = (crafting.is_offhand_item(name) if slot_name == "offhand"
                         else crafting.armor_slot_for_item(name) == slot_name)
                if valid:
                    current = self.equipped.get(slot_name)
                    if current is None:
                        # Capture where the about-to-be-equipped item
                        # is coming from BEFORE any of the dragging/
                        # drag_src bookkeeping below changes — for the
                        # common single pickup-then-place motion this
                        # is exactly the slot the player dragged it out
                        # of a moment ago.
                        source_slot = (self.drag_src
                                       if self.drag_src_area == "player" else None)
                        self.equipped[slot_name] = name
                        remaining = cnt - 1
                        if remaining <= 0:
                            self.dragging = None
                            self.drag_src = None
                            self.drag_src_area = None
                        else:
                            self.dragging = (name, remaining)
                        if slot_name == "offhand":
                            self._on_offhand_equipped(name, source_slot)
                        elif slot_name in crafting.ARMOR_SLOTS:
                            self._on_armor_equipped(slot_name, name, source_slot)
                    elif current != name and cnt == 1:
                        source_slot = (self.drag_src
                                       if self.drag_src_area == "player" else None)
                        self.equipped[slot_name] = name
                        self.dragging      = (current, 1)
                        self.drag_src      = clicked_idx
                        self.drag_src_area = "equip"
                        if slot_name == "offhand":
                            # Same reasoning as the pickup branch above
                            # — currently unreachable in practice since
                            # OFFHAND_ITEMS is a single-item set today
                            # (both `current` and `name` would have to
                            # be "torch", making current != name always
                            # False), but kept here for correctness if
                            # a second off-hand item type is ever added
                            # — this swap path would then have the
                            # exact same used-torch merge risk as the
                            # plain pickup path does.
                            self._on_offhand_removed(current, source_slot)
                            self._on_offhand_equipped(name, source_slot)
                        elif slot_name in crafting.ARMOR_SLOTS:
                            # UNLIKE offhand, this path is genuinely live
                            # for armor today: a slot like "helmet" fits
                            # more than one item (iron_helmet, gold_
                            # helmet, ...), so dragging a different
                            # material directly onto an already-worn
                            # piece hits current != name for real — e.g.
                            # swapping a worn iron helmet straight for a
                            # held gold one in one motion. Both calls
                            # matter here, not just for correctness: the
                            # departing piece needs its durability banked
                            # (on_armor_removed) exactly as it would from
                            # a plain unequip, and the incoming piece
                            # needs on_armor_equipped to check whether
                            # ITS OWN source slot had any banked wear —
                            # skipping either would silently reset one
                            # side's tracked durability.
                            self._on_armor_removed(slot_name, current, source_slot)
                            self._on_armor_equipped(slot_name, name, source_slot)
                    # else: same type already worn/held, or holding >1 of
                    # a different item — nothing in an equip slot stacks,
                    # so no-op either way.
            self.sync_slots_to_inv()
            return

        # Minecraft: right-clicking a slot that holds a DIFFERENT item while
        # carrying a stack swaps them, exactly like a left-click does. (Only
        # same-item / empty slots take the "place one" behaviour below.)
        if button == 3 and self.dragging is not None:
            _t = (self.craft_grid_basic if area == "craft" else self.slots)[clicked_idx]
            if _t is not None and _t[0] != self.dragging[0]:
                button = 1

        # ── Basic 2x2 craft grid: plain slots, any item allowed ────────
        if area == "craft":
            grid = self.craft_grid_basic
            if shifted and self.dragging is None:
                # Shift-click a grid cell: back into the inventory, main grid
                # first then hotbar (Minecraft). What does not fit stays put.
                item = grid[clicked_idx]
                if item is not None:
                    leftover, _ = self.deliver_to_player(item[0], item[1])
                    grid[clicked_idx] = (item[0], leftover) if leftover > 0 else None
                self.sync_slots_to_inv()
                return
            if button == 1:
                if self.dragging is None:
                    if grid[clicked_idx] is not None:
                        self.dragging      = grid[clicked_idx]
                        self.drag_src      = clicked_idx
                        self.drag_src_area = "craft"
                        grid[clicked_idx] = None
                else:
                    target    = grid[clicked_idx]
                    name, cnt = self.dragging
                    if target is None or target[0] == name:
                        new_target, leftover = self.merge_stack(target, name, cnt)
                        grid[clicked_idx] = new_target
                        self.dragging = (name, leftover) if leftover > 0 else None
                        if self.dragging is not None:
                            self.drag_src      = clicked_idx
                            self.drag_src_area = "craft"
                        else:
                            self.drag_src      = None
                            self.drag_src_area = None
                    else:
                        grid[clicked_idx] = self.dragging
                        if (self.drag_src_area == "craft" and self.drag_src is not None
                                and grid[self.drag_src] is None):
                            grid[self.drag_src] = target
                            self.dragging      = None
                            self.drag_src      = None
                            self.drag_src_area = None
                        elif (self.drag_src_area == "player" and self.drag_src is not None
                                and self.slots[self.drag_src] is None):
                            self.slots[self.drag_src] = target
                            self.dragging      = None
                            self.drag_src      = None
                            self.drag_src_area = None
                        else:
                            # The held stack has no EMPTY source slot to hand
                            # the other item back to (a crafted result, an
                            # armor piece, or a source slot that was refilled
                            # in the meantime). Minecraft puts it on the
                            # cursor -- it must never be deleted/overwritten.
                            self.dragging      = target
                            self.drag_src      = clicked_idx
                            self.drag_src_area = "craft"
            elif button == 3:
                if self.dragging:
                    target    = grid[clicked_idx]
                    name, cnt = self.dragging
                    if target is None or target[0] == name:
                        new_target, unplaced = self.merge_stack(target, name, 1)
                        if unplaced == 0:
                            grid[clicked_idx] = new_target
                            remaining = cnt - 1
                            if remaining <= 0:
                                self.dragging = None
                                self.drag_src = None
                                self.drag_src_area = None
                            else:
                                self.dragging = (name, remaining)
                        # else: slot at cap — reject, nothing changes
                else:
                    item = grid[clicked_idx]
                    if item is not None:
                        name, cnt = item
                        taken, left = slot_rules.half_split(cnt)   # larger half
                        self.dragging      = (name, taken)
                        self.drag_src      = clicked_idx
                        self.drag_src_area = "craft"
                        grid[clicked_idx] = (name, left) if left > 0 else None
            self.sync_slots_to_inv()
            return

        # ── Player hotbar / main grid ────────────────────────────────
        # (Minecraft-style pick up / place / swap / split, plus
        # is_slot_locked-aware merge blocking and on_item_relocated
        # notifications added on top — see _blocks_merge just below and
        # both callbacks' own docstrings in __init__ for why)

        # ── Shift-click: send the stack where Minecraft would ────────
        if shifted and self.dragging is None:
            item = self.slots[clicked_idx]
            if item is not None:
                # Armor goes straight onto the body when its slot is free.
                armor_slot = crafting.armor_slot_for_item(item[0])
                if (armor_slot in crafting.ARMOR_SLOTS
                        and self.equipped.get(armor_slot) is None):
                    self.slots[clicked_idx] = None
                    self.equipped[armor_slot] = item[0]
                    self._on_armor_equipped(armor_slot, item[0], clicked_idx)
                else:
                    self.quick_move_hotbar_main(clicked_idx)
            self.sync_slots_to_inv()
            return

        # ── LMB: pick up / place / swap ──────────────────────────────
        if button == 1:
            if self.dragging is None:
                if self.slots[clicked_idx] is not None:
                    self.dragging      = self.slots[clicked_idx]
                    self.drag_src      = clicked_idx
                    self.drag_src_area = "player"
                    self.slots[clicked_idx] = None
            else:
                target = self.slots[clicked_idx]
                name, cnt = self.dragging
                if target is not None and target[0] == name and self._blocks_merge(clicked_idx):
                    pass  # locked on one side or the other — refuse
                          # the combine outright; nothing changes,
                          # keep dragging exactly what was in hand
                elif target is None or target[0] == name:
                    was_empty = target is None
                    prior_src = self.drag_src if self.drag_src_area == "player" else None
                    new_target, leftover = self.merge_stack(target, name, cnt)
                    self.slots[clicked_idx] = new_target
                    if leftover > 0:
                        self.dragging      = (name, leftover)
                        self.drag_src      = clicked_idx
                        self.drag_src_area = "player"
                    else:
                        if was_empty and prior_src is not None:
                            self._on_item_relocated(prior_src, clicked_idx)
                        self.dragging      = None
                        self.drag_src      = None
                        self.drag_src_area = None
                else:
                    self.slots[clicked_idx]   = self.dragging
                    if (self.drag_src_area == "player" and self.drag_src is not None
                            and self.drag_src != clicked_idx
                            and self.slots[self.drag_src] is None):
                        self.slots[self.drag_src] = target
                        self._on_slots_swapped(self.drag_src, clicked_idx)
                        self.dragging      = None
                        self.drag_src      = None
                        self.drag_src_area = None
                    elif (self.drag_src_area == "craft" and self.drag_src is not None
                            and self.craft_grid_basic[self.drag_src] is None):
                        self.craft_grid_basic[self.drag_src] = target
                        self.dragging      = None
                        self.drag_src      = None
                        self.drag_src_area = None
                    else:
                        # No EMPTY slot to hand the other item back to (a
                        # crafted result, an armor piece, or a source slot
                        # that was refilled meanwhile). Minecraft puts it on
                        # the cursor -- it must never be deleted/overwritten.
                        self.dragging      = target
                        self.drag_src      = clicked_idx
                        self.drag_src_area = "player"

        # ── RMB: pick up the larger half (idle) / place one (held) ───
        elif button == 3:
            if self.dragging:
                target    = self.slots[clicked_idx]
                name, cnt = self.dragging
                if target is not None and target[0] == name and self._blocks_merge(clicked_idx):
                    pass  # locked on one side or the other — refuse
                elif target is None or target[0] == name:
                    was_empty = target is None
                    prior_src = self.drag_src if self.drag_src_area == "player" else None
                    new_target, unplaced = self.merge_stack(target, name, 1)
                    if unplaced == 0:
                        self.slots[clicked_idx] = new_target
                        remaining = cnt - 1
                        if remaining <= 0:
                            if was_empty and prior_src is not None:
                                self._on_item_relocated(prior_src, clicked_idx)
                            self.dragging      = None
                            self.drag_src      = None
                            self.drag_src_area = None
                        else:
                            self.dragging = (name, remaining)
                    # else: slot at cap — reject, nothing changes
            else:
                item = self.slots[clicked_idx]
                if item is not None:
                    name, cnt = item
                    # Minecraft: right-click takes the LARGER HALF (5 -> 3,
                    # leaving 2). A lone item is taken whole -- and then,
                    # exactly as before, it's the same single item that was
                    # tracked at this slot.
                    taken, left = slot_rules.half_split(cnt)
                    self.dragging      = (name, taken)
                    self.drag_src      = clicked_idx
                    self.drag_src_area = "player"
                    self.slots[clicked_idx] = (name, left) if left > 0 else None

        self.sync_slots_to_inv()