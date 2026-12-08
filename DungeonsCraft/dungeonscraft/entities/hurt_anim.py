"""
hurt_anim.py
------------
The "I just got hit" flinch, shared by the player, monsters (elves too) and animals.

It reuses the first frames of each creature's DEATH art -- the lean-back recoil -- and
plays them forward and back (frame 1, 2, 1 for HURT_FRAMES = (0, 1)) over HURT_ANIM_S
seconds (0.30 s by default; change HURT_ANIM_S here, or override it on a class), then the normal walk sprite returns. The later death frames (already falling over,
crumbling, lying down) are never used, they would read as dying rather than flinching.

A creature that ships dedicated flinch art (the undead's stan/ strip -- see
Monster.HURT_ART_FOLDER) uses that instead of the death frames; the function itself is the
same, it is just handed a different list.

Purely visual: it never changes a hitbox, movement or an attack, it never hides the sprite
or touches its alpha, and it is timestamp based -- it expires by itself, whatever the
creature's update path does or doesn't do that frame. A creature mid-swing keeps its attack
frames (the flinch is skipped, only the hit particles show) and a killing blow goes straight
to the real death animation.
"""
from __future__ import annotations

import pygame

HURT_ANIM_S = 0.30           # total length of the flinch (each of the 3 poses ~0.1 s)
HURT_FRAMES = (0, 1)         # 0-based indices into the creature's death frames


def start(busy: bool = False):
    """Timestamp (ms) to remember when a hit lands, or None when no flinch should play
    (the creature is busy, e.g. mid-swing)."""
    return None if busy else pygame.time.get_ticks()


def hurt_frame(frames, ids, started_ms, duration_s: float = HURT_ANIM_S, now_ms=None):
    """The death frame to show for the flinch right now, or None if there is none (never
    hit, or it is over). `ids` ping-pong: (0, 1) plays 0, 1, 0, each for a third of
    `duration_s`."""
    if started_ms is None:
        return None
    now = pygame.time.get_ticks() if now_ms is None else now_ms
    t = (now - started_ms) / 1000.0
    if t < 0.0 or t >= duration_s:
        return None
    ids = [i for i in ids if 0 <= i < len(frames)]
    if not ids:
        return None
    seq = ids + ids[-2::-1] if len(ids) > 1 else ids
    return frames[seq[min(len(seq) - 1, int(t / duration_s * len(seq)))]]