"""Vearn's strategic AI: spacing, spell targeting, and shadow-step repositioning."""
import math
from pathlib import Path

import pygame

from dungeonscraft.netherfall.vearn import Vearn

ROOT = Path(__file__).resolve().parents[1]
TS = 32


def _make_vearn():
    assets = ROOT / "assets" / "monster"
    v = Vearn((20 * TS, 20 * TS), TS, assets, scale=2)
    v.home_px = (20 * TS, 20 * TS)
    v.arena_radius_px = 7.6 * TS
    return v


def _blocked(tx, ty):
    return not (0 <= tx < 40 and 0 <= ty < 40)


def _no_colliders(_rect):
    return []


def _step(v, player_rect, dt=1 / 60):
    v.update(dt, player_rect, _no_colliders, 40, 40, _blocked)
    v.player_hits.clear()
    v.sound_events.clear()
    v.pending_summons.clear()


def test_vearn_keeps_his_distance_and_casts_instead_of_rushing():
    v = _make_vearn()
    player = pygame.Rect(0, 0, 14, 10)
    player.center = (20 * TS, 26 * TS)            # 6 tiles away
    casts = []
    for i in range(60 * 8):
        old = v.casting["kind"] if v.casting else None
        _step(v, player)
        if v.casting and v.casting["kind"] != old:
            casts.append(v.casting["kind"])
        if i > 60:
            d = math.hypot(player.centerx - v.rect.centerx,
                           player.centery - v.rect.centery) / TS
            assert d > 3.5                     # never walks into sword range of a still target
    assert casts and set(casts) <= {"orb", "eruption", "slam", "summon"}


def test_orb_aim_leads_a_moving_player():
    v = _make_vearn()
    v._player_vel.update(TS * 6.0, 0.0)          # player sprinting right
    player = pygame.Rect(0, 0, 14, 10)
    player.center = (20 * TS + 5 * TS, 20 * TS)
    v._begin_cast("orb", player)
    assert v.casting["target"][0] > player.centerx   # aimed ahead of the player


def test_eruption_predicts_and_rings_the_target_area():
    v = _make_vearn()
    v._player_vel.update(0.0, TS * 6.0)          # running down
    player = pygame.Rect(0, 0, 14, 10)
    player.center = (20 * TS, 20 * TS + 2 * TS)
    v._begin_cast("eruption", player)
    assert len(v.pillars) == 3                   # phase 1
    first = v.pillars[0]
    assert first["y"] > player.centery + TS      # lands ahead of the player
    # current spot is covered too, and the last pillar rings the prediction to cut off sidesteps
    assert min(math.hypot(p["x"] - player.centerx, p["y"] - player.centery)
               for p in v.pillars[1:]) < TS * 0.6
    assert any(0.9 * TS < math.hypot(p["x"] - first["x"], p["y"] - first["y"]) < 1.9 * TS
               for p in v.pillars[1:])


def test_shadow_step_escapes_melee_range():
    v = _make_vearn()
    player = pygame.Rect(0, 0, 14, 10)
    player.center = (20 * TS + TS, 20 * TS)      # right in his face
    before = math.hypot(player.centerx - v.rect.centerx, player.centery - v.rect.centery) / TS
    v._blink_cd = 0.0
    _step(v, player)
    after = math.hypot(player.centerx - v.rect.centerx, player.centery - v.rect.centery) / TS
    assert after > before
    assert after > 3.5
    assert v.blinks                              # teleport VFX queued
    assert v._blink_cd > 0


def test_walking_near_pillars_does_not_vibrate():
    """Steering around a pillar/edge must commit to a way round, not flip every frame."""
    import random

    cx, cy = 20, 15
    radius = 8.0 * TS
    pillars = set()
    for k in range(8):
        a = k * math.pi / 4 + math.pi / 8
        pillars.add((round(cx + math.cos(a) * 6.4), round(cy + math.sin(a) * 6.4)))

    def blocked(tx, ty):
        return math.hypot(tx - cx, ty - cy) > 7.6 or (tx, ty) in pillars

    def colliders(rect):
        out = []
        for ty in range(rect.top // TS - 1, rect.bottom // TS + 2):
            for tx in range(rect.left // TS - 1, rect.right // TS + 2):
                if blocked(tx, ty):
                    out.append(pygame.Rect(tx * TS, ty * TS, TS, TS))
        return out

    assets = ROOT / "assets" / "monster"
    for seed in range(4):
        random.seed(seed)
        v = Vearn((cx * TS + TS // 2, cy * TS + TS // 2), TS, assets, scale=2)
        v._rng.seed(seed)
        v._strafe_flip_t = random.uniform(1.8, 3.2)
        v.home_px = (cx * TS + TS // 2, cy * TS + TS // 2)
        v.arena_radius_px = radius
        player = pygame.Rect(0, 0, 14, 10)
        player.center = (int(13.5 * TS), int(15.5 * TS))   # tucked near a pillar
        prev_pos = pygame.Vector2(v.rect.center)
        prev_step = None
        reversals = 0
        for _ in range(60 * 6):
            v.update(1 / 60, player, colliders, 40, 30, blocked,
                     reachable_check=lambda a, b: True)
            v.player_hits.clear(); v.sound_events.clear(); v.pending_summons.clear()
            pos = pygame.Vector2(v.rect.center)
            step = pos - prev_pos
            prev_pos = pos
            if step.length() > 0.05 and prev_step is not None and prev_step.length() > 0.05:
                if prev_step.dot(step) < -0.3 * prev_step.length() * step.length():
                    reversals += 1
            prev_step = step if step.length() > 0.05 else None
        assert reversals <= 6, f"seed {seed}: {reversals} direction reversals near pillar"
