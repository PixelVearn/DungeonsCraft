"""
lighting.py
-----------
Day/night cycle and light-source rendering (torches, campfires, burning
furnaces), Minecraft-style: the world gradually darkens toward night and
lightens toward day, and placed fire sources punch a soft, glowing hole
of visibility into that darkness around themselves.

Underground (dungeon/deep depths) ignores the day/night cycle entirely
and is always at a fixed, deeper darkness than even the darkest
overworld night — there's no sky down there, so "what time it is on the
surface" doesn't apply. See DayNightClock.night_alpha's is_underground
parameter.

Two pieces:

  DayNightClock  — pure function of elapsed playtime (and whether the
                    player is currently underground) -> the darkness
                    alpha for that moment. Stateless besides its class
                    constants; needs no save/load handling of its own
                    since it derives everything from game_panel state
                    (_playtime, current_depth) that's already tracked/
                    persisted elsewhere.

  LightingSystem — owns the actual darkness-overlay surface and the
                    cached radial-gradient "light stamps" used to punch
                    holes in it. Call draw() once per frame, after the
                    world/entities/particles are drawn and before the
                    UI — see game_panel._draw_frame's call site.

Usage from game_panel.py:

    from lighting import DayNightClock, LightingSystem

    # in __init__:
    self.lighting = LightingSystem()

    # in _draw_frame, after drawing the world/entities/particles,
    # before drawing the UI:
    night_alpha = DayNightClock.night_alpha(
        self._playtime, is_underground=self.current_depth != DEPTH_OVERWORLD)
    self.lighting.draw(self.screen, night_alpha, self._active_light_sources(),
                        self.tile_size, self.camera.offset)

`_active_light_sources()` (added to GamePanel) enumerates torches,
campfires, and burning furnaces the same way _tick_fire_particles
already does for particle spawning — see that method's own docstring
for why iterating world.objects/wall_torches directly is the cheap way
to find "which of these few things are fire sources" without
re-deriving WorldMap.draw()'s tile loop a second time.
"""
from __future__ import annotations

import math
import numpy as np
import pygame


# ─────────────────────────────────────────────────────────────────────
# Day/night clock
# ─────────────────────────────────────────────────────────────────────

class DayNightClock:
    """Stateless — every method is a pure function of elapsed playtime
    seconds. Nothing here needs saving/loading on its own since
    game_panel._playtime (the only input) is already persisted."""

    # Real-world seconds for one full in-game day/night cycle. Not tied
    # to Minecraft's exact 20-minute day — chosen to feel like a
    # meaningful, regularly-experienced cycle in a normal play session
    # without night dragging on so long it becomes a chore. Change this
    # one constant to retune the whole game's day length.
    DAY_LENGTH_SECONDS = 1200.0  # 20 real minutes per full cycle (was 12; same as Minecraft)

    # Darkness overlay alpha (0-255) at the deepest point of night.
    # Deliberately NOT 255 — a fully opaque overlay would make even
    # torch-lit areas pitch black outside their exact light radius,
    # which reads as broken rather than atmospheric. This cap is what
    # lets nearby unlit terrain still be faintly visible at night,
    # matching how Minecraft's own night is dim rather than absolute.
    MAX_NIGHT_ALPHA = 215

    # Darkness alpha underground (any dungeon/deep depth), CONSTANT
    # regardless of playtime/time-of-day — there's no sky underground,
    # so "what time it is on the surface" is irrelevant down there; it
    # is simply always dark, exactly like Minecraft caves. Deliberately
    # higher than MAX_NIGHT_ALPHA (not just equal to it) so dungeons
    # read as genuinely darker than even the deepest overworld night,
    # not merely "night all the time" — and so a torch/campfire's light
    # has more dramatic visual payoff underground, where lighting your
    # way matters most. Still short of a literal 255 for the same
    # reason MAX_NIGHT_ALPHA isn't 255: a torch-lit dungeon room should
    # still show a faint gradient into the darkness around the light's
    # edge, not a razor-sharp cutoff into flat pure black.
    DUNGEON_ALPHA = 245

    # Fraction-of-day boundaries for each phase, as (start, end) pairs.
    # frac=0.0 is an arbitrary anchor (not meant to represent a specific
    # clock time) — a fresh save simply starts partway into "night" at
    # frac=0.0 and cycles from there. Dawn/dusk each span a 0.05 slice
    # (a bit over half a real minute at the default day length) — long
    # enough for the transition to read as gradual, short enough that
    # the game doesn't spend a huge share of the cycle mid-transition.
    NIGHT_END    = 0.25   # night -> dawn
    DAWN_END     = 0.30   # dawn  -> day
    DAY_END      = 0.70   # day   -> dusk
    DUSK_END     = 0.75   # dusk  -> night (loops back to NIGHT_END next cycle)

    # _playtime value a NEW game starts at: the first instant of full
    # daylight (end of dawn), like Minecraft where a new world begins in
    # the morning -- instead of at 0.0, which is deep in the night.
    START_TIME   = DAWN_END * DAY_LENGTH_SECONDS

    @classmethod
    def day_fraction(cls, playtime_seconds: float) -> float:
        """0.0-1.0 position within the current day/night cycle. Purely
        a function of playtime — has no notion of depth/underground
        itself; see night_alpha for where that's actually applied.
        Still meaningful to call directly underground (e.g. a future
        UI clock the player can check regardless of depth), so this
        deliberately isn't the place that short-circuits for depth."""
        return (playtime_seconds % cls.DAY_LENGTH_SECONDS) / cls.DAY_LENGTH_SECONDS

    @classmethod
    def day_number(cls, playtime_seconds: float) -> int:
        """Which full day/night cycle the game is currently in, as a
        plain non-negative int — the F3 "Day N" counter, same idea as
        Minecraft's own debug screen. Vanilla's day count is a literal
        floor-division of elapsed time by day length (day 0 is ticks
        0-23999, day 1 is 24000-47999, and so on — a brand-new world
        starts at Day 0, not Day 1, even though players colloquially
        call that first period "day one"). This mirrors that exact
        technical convention rather than the colloquial one, matching
        how the rest of this class already treats frac=0.0 as an
        arbitrary technical anchor rather than "day 1 morning" — see
        the class docstring above and NIGHT_END/DAWN_END/DAY_END/
        DUSK_END for the same "engine-accurate over player-friendly"
        choice already made for phase boundaries.

        This is the ONLY new piece of state this adds — still a pure
        function of playtime, nothing to save/load on its own, same as
        every other method here. Uses plain // rather than combining
        with day_fraction's % (which discards the day count entirely
        to get its own answer) since the two need different halves of
        the same division and neither is cheaply derivable from the
        other's result alone.
        """
        # The counter ticks over at MORNING (frac == DAWN_END), like
        # Minecraft's own day count (it increments at sunrise), NOT at the
        # arbitrary frac=0.0 anchor in the middle of the night. A fresh
        # new game starts at the first morning (START_TIME) = Day 0;
        # each following morning adds one. (Old saves that are still
        # inside their very first night read as Day 0.) This is also what makes sleeping count:
        # skip_to_morning() always lands exactly on DAWN_END, so sleeping
        # through a night always advances the day by one -- before, a
        # sleep from the early-night part of a cycle landed later in the
        # SAME cycle and the counter stayed put.
        return max(0, int(math.floor(playtime_seconds / cls.DAY_LENGTH_SECONDS
                                     - cls.DAWN_END)))

    @staticmethod
    def _smoothstep(t: float) -> float:
        """Ease in/out cubic, t clamped to [0,1] first. Used so dawn/dusk
        transitions accelerate-then-decelerate rather than moving at a
        constant linear rate, which reads as far more natural for a
        gradual lighting change than a mechanical straight-line fade."""
        t = 0.0 if t < 0.0 else (1.0 if t > 1.0 else t)
        return t * t * (3.0 - 2.0 * t)

    @classmethod
    def night_alpha(cls, playtime_seconds: float, is_underground: bool = False) -> float:
        """0.0 (full daylight, no overlay) to MAX_NIGHT_ALPHA (deepest
        overworld night) for the given playtime — smoothly eased
        through dawn/dusk, held flat through the rest of day/night, per
        the phase boundaries above.

        is_underground=True SHORT-CIRCUITS all of that and returns the
        constant DUNGEON_ALPHA instead — playtime is not even consulted
        in that branch. Deliberately a plain bool rather than this
        module reaching into world_state's depth constants itself
        (DEPTH_OVERWORLD/DEPTH_DUNGEON/DEPTH_DEEP): keeps this module
        decoupled from that one, matching how it already takes
        tile_size/camera_offset as plain values elsewhere rather than
        importing anything world/game-state-shaped. game_panel.py is
        responsible for the `current_depth != DEPTH_OVERWORLD`
        translation at the call site.
        """
        if is_underground:
            return cls.DUNGEON_ALPHA
        frac = cls.day_fraction(playtime_seconds)
        if frac < cls.NIGHT_END:
            return cls.MAX_NIGHT_ALPHA
        elif frac < cls.DAWN_END:
            t = (frac - cls.NIGHT_END) / (cls.DAWN_END - cls.NIGHT_END)
            return cls.MAX_NIGHT_ALPHA * (1.0 - cls._smoothstep(t))
        elif frac < cls.DAY_END:
            return 0.0
        elif frac < cls.DUSK_END:
            t = (frac - cls.DAY_END) / (cls.DUSK_END - cls.DAY_END)
            return cls.MAX_NIGHT_ALPHA * cls._smoothstep(t)
        else:
            return cls.MAX_NIGHT_ALPHA

    @classmethod
    def phase_name(cls, playtime_seconds: float, is_underground: bool = False) -> str:
        """Human-readable current phase: "Night", "Dawn", "Day", or
        "Dusk" — same four phases/boundaries night_alpha uses, just
        returning a label instead of the continuous alpha.

        is_underground does NOT change the result here — this always
        reports the REAL surface phase for the given playtime,
        regardless of depth. Dungeons sit at real overworld
        coordinates (see world_state — a dungeon tile's (wx, wy) is
        the same coordinate space the overworld above it uses) and the
        clock keeps running the entire time a player is underground,
        so "what phase is it right now" has one true answer whether
        you're on the surface or three floors down. A player who's
        been mining for a while checks this specifically to know
        whether it's day or night waiting for them when they come back
        up — reporting a fixed placeholder instead of the real phase
        would defeat that. is_underground is still accepted as a
        parameter (rather than dropped) purely so every call site can
        keep passing the same is_underground value it already computes
        for night_alpha, without needing an if/else at the call site;
        it's simply unused here.

        This is DELIBERATELY separate from what actually gets
        rendered: night_alpha's is_underground handling is unrelated
        and unchanged — a dungeon still always renders at the fixed
        DUNGEON_ALPHA darkness regardless of phase (correct: no sky
        means no dawn/dusk/day lighting change is visible down there,
        even though the phase itself keeps advancing normally). This
        method answers "what time is it really," night_alpha answers
        "how dark should this look right now" — those are two
        different questions with two different correct answers while
        underground, which is exactly why they're two separate
        methods rather than one.
        """
        frac = cls.day_fraction(playtime_seconds)
        if frac < cls.NIGHT_END:
            return "Night"
        elif frac < cls.DAWN_END:
            return "Dawn"
        elif frac < cls.DAY_END:
            return "Day"
        elif frac < cls.DUSK_END:
            return "Dusk"
        else:
            return "Night"

    @classmethod
    def is_night(cls, playtime_seconds: float, is_underground: bool = False) -> bool:
        """True during the flat 'deep night' phase specifically (not
        dawn/dusk transitions), OR unconditionally true underground —
        for anything that wants a hard day/night boolean rather than
        the continuous alpha (e.g. a future 'monsters spawn more at
        night' rule, which should almost certainly also apply
        underground, same as night_alpha's is_underground handling).
        Not currently used by LightingSystem itself, which only cares
        about the continuous alpha, but kept here since it's the
        natural home for it."""
        if is_underground:
            return True
        frac = cls.day_fraction(playtime_seconds)
        return frac < cls.NIGHT_END or frac >= cls.DUSK_END

    @classmethod
    def skip_to_morning(cls, playtime_seconds: float) -> float:
        """New _playtime value for 'sleeping in a bed skips to morning'
        (see game_panel._enter_sleep) — the smallest playtime >= the
        given one where day_fraction lands exactly at DAWN_END, the
        instant night_alpha reaches 0 and the flat daytime phase
        begins. Correct whether called during early night (frac <
        NIGHT_END — DAWN_END is still later THIS cycle) or late
        night/post-dusk (frac >= DUSK_END — DAWN_END already passed
        this cycle, so this jumps to next cycle's instead). This
        isn't itself gated by is_night() — the caller (bed sleep) is
        expected to only invoke it once is_night() is already True,
        same division of responsibility as night_alpha/is_underground
        above."""
        cycle_start = playtime_seconds - (playtime_seconds % cls.DAY_LENGTH_SECONDS)
        frac = cls.day_fraction(playtime_seconds)
        if frac < cls.DAWN_END:
            return cycle_start + cls.DAWN_END * cls.DAY_LENGTH_SECONDS
        return cycle_start + cls.DAY_LENGTH_SECONDS + cls.DAWN_END * cls.DAY_LENGTH_SECONDS


# ─────────────────────────────────────────────────────────────────────
# Light source rendering
# ─────────────────────────────────────────────────────────────────────

class LightKind:
    """Radius (in TILES, converted to px at draw time via tile_size —
    same convention as shadow.py and the fire-ambience sound range) and
    relative brightness for each source type. Torches are small and
    personal; campfires are the biggest, communal light; furnaces light
    a moderate area — they're a heat/crafting source first, not really
    built for lighting, so they get less reach than a dedicated
    campfire."""
    TORCH   = (5.0, 255)
    # Daylight falling down the way out of a Dungeon (not the Deep): smaller and softer than a
    # torch, slightly cool.  Enough to find the up stair, not to light a room.
    STAIR_DAYLIGHT = (3.5, 210, (215, 230, 255))
    CAMPFIRE = (6.5, 255)
    FURNACE  = (4, 220)
    # Night Vision potion: a small, dimmer glow around the DRINKER only.
    # Deliberately smaller/weaker than a torch. Never placed in the world
    # -- see GamePanel._night_vision_light.
    NIGHT_VISION = (10, 190)
    # Lava: Minecraft gives lava light level 15 -- the brightest there is (torch 14).
    # The optional 3rd value is a COLOUR (r, g, b): the glow is warm orange instead of
    # neutral grey, so a lava-lit cave really looks molten. Used for every lava cell,
    # see GamePanel._enumerate_fire_sources / lava.LavaSim.lamps.
    LAVA = (5.5, 255, (255, 176, 92))
    # Magma slimes: their body is fire and embers rise off them, so they carry a small warm
    # glow as they hop. Deliberately dimmer and shorter-reaching than a torch (5.0 / 255).
    MAGMA_SLIME = (3.0, 200, (255, 140, 70))
    # Netherfall (see netherfall/dimension.py).  They live here so prewarm() builds their stamps at
    # startup: Vearn's 6-tile glow is a big stamp, and building it live the first time the boss
    # (or a skull gate) came into view was a visible hitch.
    NETHER_GATE_OPEN = (4.5, 255, (170, 110, 255))     # the swirling gate glows violet
    NETHER_GATE_LIT = (2.4, 190, (255, 80, 60))        # glowing red eyes of a complete gate
    NETHER_VEARN = (6.0, 230, (255, 120, 60))


class LightingSystem:
    """Owns the darkness-overlay surface and cached light-gradient
    stamps. One instance lives on GamePanel for the whole session —
    see this module's docstring for wiring."""

    def __init__(self):
        self._light_stamp_cache: dict[tuple[int, int], pygame.Surface] = {}
        self._darkness_surf: pygame.Surface | None = None
        self._darkness_surf_size: tuple[int, int] | None = None

    def prewarm(self, tile_size: int) -> None:
        """
        Build every LightKind's stamp right now, at the given
        tile_size, instead of waiting for the first real torch/
        campfire/furnace to trigger a cache miss live during gameplay.
        Call once, right after construction, once tile_size is known
        (see game_panel.GamePanel.__init__) — the set of LightKind
        values is fixed, so this is a small, one-time
        cost (a handful of ms total, not per-light) paid during
        startup rather than as an unpredictable hitch whenever a
        player happens to place their first torch. Keep this list in
        sync when a new LightKind is added.

        Safe to call again after a display-scale change (tile_size
        changed) — that just warms the NEW size's stamps too; the old
        size's stamps already in cache are simply never looked up
        again and sit unused, exactly as they would if this were never
        called at all (see _get_light_stamp's cache-key comment).
        """
        for kind in (LightKind.TORCH, LightKind.CAMPFIRE, LightKind.FURNACE,
                     LightKind.NIGHT_VISION, LightKind.STAIR_DAYLIGHT, LightKind.LAVA, LightKind.MAGMA_SLIME,
                     LightKind.NETHER_GATE_OPEN, LightKind.NETHER_GATE_LIT, LightKind.NETHER_VEARN):
            self._get_light_stamp(int(kind[0] * tile_size), kind[1],
                                  kind[2] if len(kind) > 2 else None)

    def _get_darkness_surface(self, w: int, h: int) -> pygame.Surface:
        """Reuse one screen-sized surface across frames rather than
        allocating a new one every call — only rebuilt when the
        screen/window size actually changes (rare: a resize), same
        reuse-until-invalidated pattern as the light-stamp cache below.

        It is an OPAQUE, display-format "lightmap" (gray = how much of the
        scene shows through: 255 = full daylight, 0 = pitch black), not a
        per-pixel-alpha black overlay. Darkening the screen by an alpha A
        is exactly screen * (255 - A) / 255, which is what multiplying by
        a gray of (255 - A) does -- the same picture, but the opaque
        multiply blit is much cheaper than a full-screen SRCALPHA blend
        (about 3x at 1080p, and the gap grows with resolution)."""
        if self._darkness_surf is None or self._darkness_surf_size != (w, h):
            self._darkness_surf = pygame.Surface((w, h)).convert()
            self._darkness_surf_size = (w, h)
        return self._darkness_surf

    def _get_light_stamp(self, radius_px: int, strength: int, tint=None) -> pygame.Surface | None:
        """Cached radial gradient: opaque-black at the stamp's own
        alpha channel center (strength), fading smoothly and
        CONTINUOUSLY (per-pixel, not in discrete rings) to fully
        transparent at its edge. Punched into the darkness overlay with
        BLEND_RGBA_SUB (see draw()) — subtracting more alpha near the
        light's center locally cancels out the night darkness there,
        fading back to full darkness at the light's edge.

        Built with numpy (vectorized per-pixel distance + falloff, then
        written straight into the surface's alpha channel via
        surfarray) rather than pygame.draw.circle rings. An earlier
        version drew ~20 concentric flat-alpha rings, which was cheap
        to build but produced clearly visible banding — each ring is a
        hard, uniform-alpha step, and at real light radii (multiple
        tiles = 100+ px) each band ends up 10+ px wide, which reads as
        distinct circles rather than a smooth glow (this is exactly
        what showed up in testing: visible rings around every torch/
        campfire, worse where multiple overlapped). A true per-pixel
        gradient has no minimum step size, so there is nothing to see
        as a "ring" in the first place.

        Uses an ease-out-quad falloff — (1-t)^2, brightest right at the
        source with a long gentle tail — the same curve shape
        SoundManager's fire-ambience volume falloff already uses
        elsewhere in this codebase, rather than a symmetric smoothstep:
        light falling off fastest right at the source and tapering
        gently reads as a more natural glow than a flat-topped-then-
        steep curve, which still has enough of a perceptible "edge" to
        contribute to the banding look even once individual steps are
        removed.

        Keyed by (radius_px, strength) exactly as before — same torch/
        campfire/furnace share one cached stamp regardless of count.
        The numpy build itself isn't free (~3-12ms depending on
        radius, measured), which is why GamePanel proactively
        pre-warms every known LightKind's stamp once at startup via
        prewarm() rather than leaving the first-ever torch/campfire/
        furnace a player encounters to pay that cost live, mid-frame.
        """
        if radius_px <= 0 or strength <= 0:
            return None
        key = (radius_px, strength, tint)        # tint = optional (r, g, b) colour of the glow
        stamp = self._light_stamp_cache.get(key)
        if stamp is None:
            size = radius_px * 2
            yy, xx = np.mgrid[0:size, 0:size]
            dist = np.sqrt((xx - radius_px) ** 2 + (yy - radius_px) ** 2)
            t = np.clip(dist / radius_px, 0.0, 1.0)
            falloff = 1.0 - (1.0 - t) ** 2   # ease-out-quad, see docstring
            alpha = (strength * (1.0 - falloff)).astype(np.uint8)

            # Opaque gray stamp: its brightness at each pixel IS the old alpha
            # value. It is ADDED (saturating) onto the lightmap in draw(),
            # which is the same thing as the old BLEND_RGBA_SUB of that alpha
            # from the darkness overlay (max(0, A - s) == 255 - min(255, 255 - A + s)).
            stamp = pygame.Surface((size, size))
            rgb_view = pygame.surfarray.pixels3d(stamp)
            if tint is None:
                rgb_view[:, :, :] = alpha.T[:, :, None]   # surfarray is (x, y); mgrid gave (y, x)
            else:                                         # coloured glow: scale each channel
                for c in range(3):
                    rgb_view[:, :, c] = (alpha.T.astype(np.uint16) * int(tint[c]) // 255).astype(np.uint8)
            del rgb_view                  # release the surface lock before use elsewhere
            stamp = stamp.convert()
            self._light_stamp_cache[key] = stamp
        return stamp

    def draw(self, screen: pygame.Surface, night_alpha: float,
              light_sources: list[tuple[float, float, tuple[float, int]]],
              tile_size: int, camera_offset: pygame.Vector2) -> None:
        """
        Composite the darkness overlay (with light sources punched out
        of it) onto screen. Call after the world/entities/particles are
        drawn, before the UI — a fully opaque HUD/inventory/cursor
        drawn AFTER this is unaffected either way, but drawing this
        before them keeps the darkening strictly to the game world,
        never dimming menus or text.

        night_alpha       — 0-255, from DayNightClock.night_alpha().
                             <= 0 is a complete no-op (full daylight):
                             no surface touched, no lights punched,
                             function returns immediately. This is the
                             common case for most of a normal day, so
                             it matters that it's genuinely free, not
                             just "mostly free."
        light_sources      — list of (world_px_x, world_px_y, LightKind)
                             — world-space pixel position (same
                             coordinate frame as any other entity/tile
                             draw call) and which LightKind tuple to use
                             for that source's radius/strength.
        tile_size           — current tile size in px, radius is stored
                             in tiles and converted here so it scales
                             correctly with display scale, matching
                             shadow.py's convention.
        camera_offset       — same offset every other world-space draw
                             call already uses.
        """
        if night_alpha <= 0:
            return

        sw, sh = screen.get_width(), screen.get_height()
        lightmap = self._get_darkness_surface(sw, sh)
        g = 255 - min(255, int(night_alpha))     # how much of the scene shows through
        lightmap.fill((g, g, g))

        ox, oy = int(camera_offset.x), int(camera_offset.y)
        for wx, wy, kind in light_sources:
            radius_tiles, strength = kind[0], kind[1]
            radius_px = int(radius_tiles * tile_size)
            stamp = self._get_light_stamp(radius_px, strength, kind[2] if len(kind) > 2 else None)
            if stamp is None:
                continue
            sx = int(wx) - ox - radius_px
            sy = int(wy) - oy - radius_px
            # Cheap off-screen skip — no point compositing a light
            # whose stamp doesn't overlap the visible screen at all.
            if sx + radius_px * 2 < 0 or sx > sw or sy + radius_px * 2 < 0 or sy > sh:
                continue
            lightmap.blit(stamp, (sx, sy), special_flags=pygame.BLEND_RGB_ADD)

        screen.blit(lightmap, (0, 0), special_flags=pygame.BLEND_RGB_MULT)