"""
slot_rules.py -- Minecraft's inventory-click rules as small, pure functions.

Nothing in here knows about pygame, the UI or GamePanel. Slots are plain
lists of ``(name, count)`` tuples / ``None``, so every rule can be unit-tested
on its own and then reused by every screen (inventory, chest, crafting table,
anvil, furnace) -- that way all of them behave identically instead of each
click handler carrying its own slightly different copy.

The rules, exactly as Minecraft (Java) does them
------------------------------------------------
* RIGHT-click a stack with an EMPTY cursor  -> take the LARGER half
  (``ceil(n / 2)``) and leave ``floor(n / 2)`` behind.  5 -> take 3, leave 2.
  A single item is simply taken whole.
* SHIFT-click ("quick move") sends the stack to where it belongs using
  ``move_item_stack_to`` below, which is a port of Minecraft's
  ``AbstractContainerMenu.moveItemStackTo``:
      pass 1 - top up every matching, non-full stack in the target range
      pass 2 - fill empty slots in the target range
  and it walks the range either forwards or BACKWARDS (``reverse``):
      chest / crafting-result  -> player   : backwards  (hotbar right->left,
                                              then main grid bottom-right->up)
      crafting-grid / furnace  -> player   : forwards   (main grid first,
                                              then hotbar)
      hotbar <-> main grid                 : forwards inside the other area
* Whatever does not fit simply stays where it was; nothing is ever deleted.
"""
from __future__ import annotations

from typing import Callable, Optional, Sequence


def half_split(count: int) -> tuple[int, int]:
    """Right-click pick-up: return ``(taken, left)``.

    ``taken`` is the larger half, so ``half_split(5) == (3, 2)``,
    ``half_split(64) == (32, 32)`` and ``half_split(1) == (1, 0)``.
    """
    taken = (count + 1) // 2
    return taken, count - taken


def move_item_stack_to(
    slots: list,
    indices: Sequence[int],
    name: str,
    count: int,
    cap: int,
    *,
    reverse: bool = False,
    can_merge: Optional[Callable[[int], bool]] = None,
    can_place: Optional[Callable[[int], bool]] = None,
) -> tuple[int, list[tuple[int, str]]]:
    """Port of Minecraft's ``moveItemStackTo``.

    Tries to put ``count`` x ``name`` into ``slots`` restricted to ``indices``
    (walked backwards when ``reverse``). First it tops up existing stacks of
    the same item, then it fills empty slots. ``slots`` is modified in place.

    ``can_merge(i)`` / ``can_place(i)`` let the caller veto individual slots
    (e.g. a torch stack that is tracking burn-down must never be merged into).

    Returns ``(remaining, touched)`` where ``remaining`` is how many items did
    NOT fit and ``touched`` is a list of ``(slot_index, "merge" | "place")``
    in the order they were written -- callers use it to move per-item data
    (tool wear, torch burn-down) onto the slot that received a whole item.
    """
    order = list(indices)
    if reverse:
        order.reverse()

    remaining = count
    touched: list[tuple[int, str]] = []

    # Pass 1: merge into matching, non-full stacks.
    for i in order:
        if remaining <= 0:
            break
        s = slots[i]
        if s is None or s[0] != name:
            continue
        if can_merge is not None and not can_merge(i):
            continue
        space = cap - s[1]
        if space <= 0:
            continue
        take = min(space, remaining)
        slots[i] = (name, s[1] + take)
        remaining -= take
        touched.append((i, "merge"))

    # Pass 2: fill empty slots.
    for i in order:
        if remaining <= 0:
            break
        if slots[i] is not None:
            continue
        if can_place is not None and not can_place(i):
            continue
        take = min(cap, remaining)
        slots[i] = (name, take)
        remaining -= take
        touched.append((i, "place"))

    return remaining, touched


def can_fit(
    slots: list,
    indices: Sequence[int],
    name: str,
    count: int,
    cap: int,
    *,
    can_merge: Optional[Callable[[int], bool]] = None,
    can_place: Optional[Callable[[int], bool]] = None,
) -> bool:
    """True if ALL of ``count`` x ``name`` would fit. Touches nothing."""
    scratch = list(slots)
    remaining, _ = move_item_stack_to(
        scratch, indices, name, count, cap,
        can_merge=can_merge, can_place=can_place,
    )
    return remaining == 0
