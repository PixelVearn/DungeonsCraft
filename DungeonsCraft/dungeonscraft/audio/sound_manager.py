from pathlib import Path

import random

import pygame


class SoundManager:
    BREATH = 10.0   # seconds of silence between track end and next play

    def __init__(self, sound_dir: Path, music_volume: float = 0.5, sfx_volume: float = 0.8):
        self.sound_dir = sound_dir

        try:
            if not pygame.mixer.get_init():
                pygame.mixer.init()
        except Exception:
            pass

        self.sfx_swing      = self._load_sound("weapon_swing01.wav")
        self.sfx_damage     = self._load_sound("receivedamage.wav")
        self.sfx_hitmonster = self._load_sound("hitmonster.wav")
        self.sfx_gameover   = self._load_sound("gameover1.wav")
        self.sfx_pickup     = self._load_sound("pickupitem0.wav")
        self.sfx_treasure   = self._load_sound("treasure1.wav")
        self.sfx_door       = self._load_sound("undoor1.wav")
        self.sfx_fanfare    = self._load_sound("fanfare.wav")
        self.sfx_break      = self._load_sound("retrohurt1.wav")
        self.sfx_place      = self._load_sound("retrohurt2.wav")
        self.sfx_drink      = self._load_sound("drink0.wav")      # drinking a potion
        self.sfx_splash     = self._load_sound("waterbucket1.wav")  # bucket scoops / pours water
        self.sfx_open_inv   = self._load_sound("open_inv.wav")    # opening the inventory
        self.sfx_item_break = self._load_sound("impact2.wav")     # tool / armor snaps, held torch burns out

        # One-shot, per-play-volume sheep sounds (NOT part of the shared
        # _set_sfx_volume list below — their volume is computed fresh
        # every time they're played, from distance, rather than having
        # one static base volume like the sounds above). See
        # play_sheep_idle / play_sheep_hurt.
        self.sfx_sheep_idle = self._load_sound("sheep1.wav")
        self.sfx_sheep_hurt = self._load_sound("sheep_hurt.wav")
        # Cow: same one-shot, per-play-volume handling as the sheep (see play_cow_idle /
        # play_cow_hurt, or play_animal_idle / play_animal_hurt to pick by animal kind).
        self.sfx_cow_idle = self._load_sound("cow_moo1.wav")
        self.sfx_cow_hurt = self._load_sound("cow_hurt1.wav")
        # Chicken: same one-shot, per-play-volume handling as sheep / cow. It has three calm
        # clucks (one is picked at random each time) and a hurt sound; the egg "plop" is a world
        # sound (SPATIAL_PROFILES["egg_plop"]) and is NOT in the _set_sfx_volume list either.
        self.sfx_chicken_idle = [s for s in (self._load_sound(f"chicken_calm_#{i}.wav")
                                             for i in (1, 2, 3)) if s is not None]
        self.sfx_chicken_hurt = self._load_sound("chicken_hurt.wav")
        self.sfx_egg_plop = self._load_sound("plop_#1.wav")
        # Bow: the shot is the player's own sound, so it uses the global sfx volume (it IS in
        # the _set_sfx_volume list below), like the sword swing.
        self.sfx_bow_shoot = self._load_sound("Bow_shoot.wav")
        # Bell: per-play volume too (it depends on where the listener is
        # relative to the village the bell belongs to) -- see play_bell.
        self.sfx_bell = self._load_sound("bell_1_like_M.wav")

        # Villager "huh?" voices: any *huh_like*.wav in the sound folder.
        # A name containing "female" is a female voice, otherwise male. Several
        # takes per gender are picked at random (never the same one twice in a row).
        self._villager_voices = {"female": [], "male": []}
        self._villager_voice_last = {"female": None, "male": None}
        try:
            for fp in sorted(self.sound_dir.glob("*huh_like*.wav")):
                snd = self._load_sound(fp.name)
                if snd is not None:
                    self._villager_voices["female" if "female" in fp.name.lower() else "male"].append(snd)
        except Exception:
            pass

        # Looping ambient fire crackle (campfires + burning furnaces) — see
        # update_fire_ambience(). Distinct from the one-shot sfx above:
        # it loops continuously and its volume is re-set every frame based
        # on distance to the nearest active source, not just played once.
        self.sfx_fire = self._load_sound("fire-sound1.wav")

        # One-shot spell book sounds (the Fire Tome keeps its hellfire launch).
        self.sfx_spells = {k: self._load_sound(f"spells sounds/{k}-sound1.wav")
                           for k in ("enchant", "frost", "holy", "nature", "shadow")}
        # Reserve a dedicated channel so a burst of combat/pickup sfx
        # stealing channels from the shared pool never cuts the fire loop
        # off mid-crackle. pygame.mixer defaults to 8 channels; index 7
        # (the last one) is set aside exclusively for this.
        self.FIRE_CHANNEL_ID = 7
        self._fire_channel = None
        try:
            if pygame.mixer.get_num_channels() <= self.FIRE_CHANNEL_ID:
                pygame.mixer.set_num_channels(self.FIRE_CHANNEL_ID + 1)
            self._fire_channel = pygame.mixer.Channel(self.FIRE_CHANNEL_ID)
        except Exception:
            self._fire_channel = None
        self._fire_playing   = False
        self._fire_volume    = 0.0   # current smoothed 0.0-1.0 volume
        self._fire_pan       = 0.0   # current smoothed -1 (left) .. +1 (right)

        # ── Minecart rolling loop (see update_minecart_ambience) ──────────────
        # minecart1.wav is a ~1.7 s recording of a cart rattling along the rails. It fades in
        # and out at its ends (it is a one-shot), so a plain loop would dip to silence every
        # 1.7 s -- _make_seamless_loop cuts its steady middle and cross-fades it into itself.
        # Like the fire it owns one looping channel; unlike the fire the channel is not
        # fixed: the loop is simply restarted if anything ever takes it over.
        try:
            # more voices than the default 8, so the fire + cart loops never starve one-shots
            if pygame.mixer.get_init() and pygame.mixer.get_num_channels() < 16:
                pygame.mixer.set_num_channels(16)
        except Exception:
            pass
        self.sfx_minecart = self._load_sound("minecart1.wav")
        self.sfx_minecart_loop = self._make_seamless_loop(self.sfx_minecart) or self.sfx_minecart
        self._cart_channel = None
        self._cart_playing = False
        self._cart_volume  = 0.0     # current smoothed 0.0-1.0 volume
        self._cart_pan     = 0.0     # current smoothed -1 (left) .. +1 (right)

        # ── Portal hum (see update_portal_ambience) ───────────────────────────
        # portal_hum_loop.wav already loops cleanly (it is meant to), so no seamless-loop
        # processing is needed: it is simply looped while an open Cursed-Skull gate is near,
        # with its volume / pan re-set every frame from the player's distance to that gate.
        self.sfx_portal_hum = self._load_sound("sound vearn/portal_hum_loop.wav")
        self._portal_channel = None
        self._portal_playing = False
        self._portal_volume  = 0.0   # current smoothed 0.0-1.0 volume
        self._portal_pan     = 0.0   # current smoothed -1 (left) .. +1 (right)

        # ── Lava (see lava.py) ────────────────────────────────────────
        # Lava has no ambient loop any more: it sounds alive through random bubble pops near a
        # pool (lava_bubble_1 / lava_bubble_4 / lava_pop, one chosen at random each time) plus the one-shots made
        # by tools/make_lava_sounds.py.  Every file is optional -- a missing one is just silent.
        self.sfx_lava_pop    = self._load_sound("lava_pop.wav")      # bubble bursting
        # Each pop near lava plays one of these at random: the two kept bubble clips plus the
        # original lava_pop.wav.  Any missing file is simply skipped.
        self.sfx_lava_bubbles = [b for b in (self._load_sound("lava_bubble_1.wav"),
                                             self._load_sound("lava_bubble_4.wav"),
                                             self.sfx_lava_pop) if b is not None]
        self.sfx_lava_hiss   = self._load_sound("lava_hiss.wav")     # water meets lava / fire put out
        self.sfx_lava_burn   = self._load_sound("lava_burn.wav")     # item burns up / you catch fire
        self.sfx_lava_bucket = self._load_sound("lava_bucket.wav")   # lava bucket filled / emptied

        # Where the listener (the player) is, so any sound can be played "at"
        # a world position -- see set_listener() / play_at().
        self._listener = None        # (x_px, y_px, tile_size) or None

        self._music_volume  = music_volume
        self._sfx_volume    = sfx_volume
        # Apply sfx volume to all loaded sounds
        self._set_sfx_volume(sfx_volume)
        # Music state
        self._current_zone  = None   # "overworld" | "cave" | None
        self._breath_t      = 0.0    # countdown timer for the breath pause
        self._in_breath     = False  # True while waiting between plays
        self._menu_music_on = False  # True while the main-menu theme is the loaded track

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _load_sound(self, name: str):
        path = self.sound_dir / name
        try:
            return pygame.mixer.Sound(path)
        except Exception:
            return None

    @staticmethod
    def _make_seamless_loop(sound, trim_s: float = 0.20, fade_s: float = 0.35):
        """A copy of `sound` that loops with no gap, click or dip, or None if that cannot be
        built (no numpy, odd mixer format ...) -- the caller then keeps the plain sound.

        The recording fades in and out. Drop `trim_s` at each end (the fades), then cross-fade
        the last `fade_s` of what is left into its own first `fade_s` (equal-power), so the
        last sample flows straight into the first one of the next round."""
        if sound is None:
            return None
        try:
            import numpy as np
            init = pygame.mixer.get_init()
            if not init:
                return None
            rate = init[0]
            arr = pygame.sndarray.array(sound)
            n, xf = len(arr), int(fade_s * rate)
            a, b = int(trim_s * rate), n - int(trim_s * rate)
            if b - a < 3 * xf:
                return None
            body = arr[a:b].astype(np.float32)
            # Flatten loud single bumps (the clack that made the loop sound like a repeating
            # thump): soft-limit above 55 % of the body's peak, so the loop is an even rumble.
            peak = float(np.abs(body).max()) or 1.0
            knee = 0.55 * peak
            over = np.abs(body) > knee
            body = np.where(over, np.sign(body) * (knee + (np.abs(body) - knee) * 0.35), body)
            # Remove the DC offset so the seam can not click.
            body = body - body.mean(axis=0, keepdims=True)
            ramp = np.linspace(0.0, 1.0, xf, dtype=np.float32) * (np.pi / 2)
            fade_in, fade_out = np.sin(ramp), np.cos(ramp)
            if body.ndim == 2:
                fade_in, fade_out = fade_in[:, None], fade_out[:, None]
            loop = body[xf:].copy()
            loop[-xf:] = body[-xf:] * fade_out + body[:xf] * fade_in
            info = np.iinfo(arr.dtype) if np.issubdtype(arr.dtype, np.integer) else None
            if info is not None:
                loop = np.clip(loop, info.min, info.max)
            return pygame.sndarray.make_sound(np.ascontiguousarray(loop.astype(arr.dtype)))
        except Exception:
            return None

    # File names must match the files in the sound folder EXACTLY
    # (capitals and parentheses included -- Linux / macOS are case-sensitive).
    OVERWORLD_MUSIC = "Voxel_Horizon.wav"
    CAVE_MUSIC      = "Dungeon.wav"
    NETHER_MUSIC    = "Obsidian_Sanctum_of_Vearn.wav"    # Netherfall (the whole dimension)
    MENU_MUSIC      = "Crystalline_Echoes_(Prelude).ogg"

    def _music_path(self, zone: str) -> Path:
        name = {"overworld": self.OVERWORLD_MUSIC, "nether": self.NETHER_MUSIC}.get(zone, self.CAVE_MUSIC)
        return self.sound_dir / name

    def _start_music(self, zone: str):
        """Load and play one pass of the zone's track (loops=0 = play once)."""
        self._menu_music_on = False
        path = self._music_path(zone)
        try:
            pygame.mixer.music.load(path)
            pygame.mixer.music.set_volume(self._music_volume)
            pygame.mixer.music.play(0)   # play once; update() handles the repeat
        except Exception as e:
            print(f"[music] could not play {path}: {e}")
        self._in_breath = False
        self._breath_t  = 0.0

    # ------------------------------------------------------------------
    # Public: zone switching  (called by game_panel on stair transitions)
    # ------------------------------------------------------------------

    def play_music(self):
        """Switch to overworld music immediately."""
        if self._current_zone == "overworld" and pygame.mixer.music.get_busy():
            return                      # already playing the right track
        self._current_zone = "overworld"
        self._start_music("overworld")

    def play_menu_music(self):
        """Main-menu theme (Crystal Fantasy). Loops for as long as the menu
        is up, with no breath gap. It deliberately leaves _current_zone as
        None so update() never touches it; the game's own play_music() /
        play_cave_music() replace it the moment a game starts."""
        if self._menu_music_on and pygame.mixer.music.get_busy():
            return                      # already playing -- don't restart on re-entry
        self._current_zone = None
        self._in_breath    = False
        self._breath_t     = 0.0
        path = self.sound_dir / self.MENU_MUSIC
        try:
            pygame.mixer.music.load(path)
            pygame.mixer.music.set_volume(self._music_volume)
            pygame.mixer.music.play(-1)  # loop forever
            self._menu_music_on = True
        except Exception as e:
            # Don't fail silently: a wrong file name or an unsupported format
            # shows up here in the console.
            print(f"[menu music] could not play {path}: {e}")
            self._menu_music_on = False

    def play_cave_music(self):
        """Switch to cave/dungeon music immediately."""
        if self._current_zone == "cave" and pygame.mixer.music.get_busy():
            return                      # already playing the right track
        self._current_zone = "cave"
        self._start_music("cave")

    def play_nether_music(self):
        """Switch to the Netherfall track (Obsidian Sanctum of Vearn) immediately."""
        if self._current_zone == "nether" and pygame.mixer.music.get_busy():
            return
        self._current_zone = "nether"
        self._start_music("nether")

    def play_vearn(self, name: str, x_px: float | None = None, y_px: float | None = None,
                   volume: float = 1.0):
        """One-shot from assets/sound/sound vearn/<name>.wav (Vearn's spells, the skull gate ...).
        With a position the sound is spatial (quieter / panned with distance), without it is flat."""
        cache = self.__dict__.setdefault("_vearn_sfx", {})
        snd = cache.get(name)
        if snd is None and name not in cache:
            snd = cache[name] = self._load_sound(f"sound vearn/{name}.wav")
        if snd is None:
            return
        if x_px is None:
            vol, pan = 1.0, 0.0
        else:
            dx, dy = self._offset_tiles(x_px, y_px)
            vol = self._distance_falloff((dx * dx + dy * dy) ** 0.5, 6.0, 20.0)
            pan = self._pan_from_dx(dx)
        if vol <= 0.0:
            return
        try:
            snd.set_volume(max(0.0, min(1.0, volume * vol)))
            snd.play()
        except Exception:
            pass

    def set_music_volume(self, v: float):
        self._music_volume = max(0.0, min(1.0, v))
        try:
            pygame.mixer.music.set_volume(self._music_volume)
        except Exception:
            pass

    def set_sfx_volume(self, v: float):
        self._sfx_volume = max(0.0, min(1.0, v))
        self._set_sfx_volume(v)

    def _set_sfx_volume(self, v: float):
        sounds = [self.sfx_swing, self.sfx_damage, self.sfx_hitmonster,
                  self.sfx_gameover, self.sfx_pickup, self.sfx_treasure,
                  self.sfx_door, self.sfx_fanfare, self.sfx_break, self.sfx_place,
                  self.sfx_drink, self.sfx_open_inv, self.sfx_item_break,
                  self.sfx_splash, self.sfx_lava_pop, self.sfx_lava_hiss,
                  self.sfx_lava_burn, self.sfx_lava_bucket, *self.sfx_lava_bubbles,
                  self.sfx_bow_shoot]
        for s in sounds:
            if s:
                try: s.set_volume(v)
                except Exception: pass
        # Fire loop's audible channel volume is (sfx_volume * distance
        # falloff) — re-applied every update_fire_ambience() call, so a
        # settings change mid-loop takes effect on the very next frame
        # rather than needing the fire to restart.
        self._apply_fire_channel_volume()

    def stop_music(self):
        """Stop all music (e.g. game-over / victory)."""
        try:
            pygame.mixer.music.stop()
        except Exception:
            pass
        self._current_zone = None
        self._menu_music_on = False
        self._in_breath    = False
        self._breath_t     = 0.0

    # ------------------------------------------------------------------
    # SPATIAL AUDIO -- one shared model for every sound that has a place
    # in the world (Minecraft-style):
    #   * LOUDNESS falls with distance: full volume inside `full` tiles,
    #     eased down to silence at `max` tiles (see _distance_falloff).
    #   * PANNING: a sound to your left comes out of the left speaker more,
    #     to your right the right one (see _pan_from_dx / _pan_gains).
    # Sounds the player makes on themself (their own swing, drinking,
    # pickups, UI clicks, getting hurt, music) are NOT positional and play
    # at normal volume via the plain play_*() helpers.
    #
    # game_panel calls set_listener() once per frame, then anything that
    # happens in the world calls play_at("key", x_px, y_px) with the
    # SOURCE's position in the same pixel coordinates as player.rect.
    # ------------------------------------------------------------------

    # key -> (sound attribute, full-volume radius in tiles, silent beyond in tiles)
    SPATIAL_PROFILES = {
        "swing": ("sfx_swing",      2.0, 9.0),    # mob / villager weapon swing
        "hit":   ("sfx_hitmonster", 2.0, 10.0),   # a blow landing on a mob
        "hurt":  ("sfx_damage",     2.0, 10.0),   # a villager / non-player getting hurt
        "door":  ("sfx_door",       2.0, 12.0),   # door opening / closing
        "break": ("sfx_break",      2.0, 14.0),
        "place": ("sfx_place",      2.0, 14.0),
        "egg_plop": ("sfx_egg_plop", 1.5, 9.0),   # a chicken laying an egg
        "chest": ("sfx_treasure",   2.0, 12.0),
        "pickup": ("sfx_pickup",    2.0, 10.0),
        "lava_pop":  ("sfx_lava_bubbles", 1.5, 9.0),    # a bubble bursting on a lava pool
        "lava_hiss": ("sfx_lava_hiss", 2.0, 12.0),   # water met lava (obsidian / cobblestone)
        "lava_burn": ("sfx_lava_burn", 2.0, 12.0),   # an item / mob burning up in lava
        "splash": ("sfx_splash",    1.0, 6.0),    # something entering / leaving water (short range: a
                                                  # lake full of mobs must not be heard across the map)
    }

    PAN_RANGE_TILES = 8.0    # a source this many tiles (or more) to one side = hard pan
    PAN_STRENGTH    = 0.65   # how much the far ear is turned down at hard pan
                             # (never fully 0, so a far-left sound is still heard a little on the right)

    def set_listener(self, x_px: float, y_px: float, tile_size: float):
        """Tell the sound system where the player is (pixels, same frame as
        entity rects) and how big a tile is. Call once per frame."""
        self._listener = (x_px, y_px, max(1.0, float(tile_size)))

    def _offset_tiles(self, x_px: float, y_px: float):
        """(dx, dy) in TILES from the listener to a world-pixel position;
        (0, 0) if no listener has been set yet."""
        if self._listener is None:
            return 0.0, 0.0
        lx, ly, ts = self._listener
        return (x_px - lx) / ts, (y_px - ly) / ts

    @classmethod
    def _pan_from_dx(cls, dx_tiles: float) -> float:
        return max(-1.0, min(1.0, dx_tiles / cls.PAN_RANGE_TILES))

    @classmethod
    def _pan_gains(cls, pan: float):
        """(left, right) gain multipliers for pan in -1 (left) .. +1 (right)."""
        left  = 1.0 - max(0.0,  pan) * cls.PAN_STRENGTH
        right = 1.0 - max(0.0, -pan) * cls.PAN_STRENGTH
        return left, right

    def _play_spatial(self, sound, vol: float, pan: float = 0.0):
        """Play `sound` once on its own channel at distance-volume `vol`
        (0..1, already attenuated) with stereo `pan`, scaled by the global
        sfx volume. Compensates for a Sound's own volume (set by
        set_sfx_volume) so the sfx slider is never applied twice."""
        if sound is None or vol <= 0.0:
            return
        try:
            channel = sound.play()
            if channel is None:
                return
            base = sound.get_volume() or 1.0
            eff  = vol * self._sfx_volume / base
            l, r = self._pan_gains(pan)
            channel.set_volume(min(1.0, eff * l), min(1.0, eff * r))
        except Exception:
            pass

    def play_at(self, key: str, x_px: float, y_px: float):
        """Play a world sound (a key of SPATIAL_PROFILES) as heard from the
        listener: quieter with distance, panned toward its side, silent when
        too far away. (x_px, y_px) is the SOURCE's position in pixels."""
        prof = self.SPATIAL_PROFILES.get(key)
        if prof is None:
            return
        attr, full, far = prof
        dx, dy = self._offset_tiles(x_px, y_px)
        vol = self._distance_falloff((dx * dx + dy * dy) ** 0.5, full, far)
        snd = getattr(self, attr, None)
        if isinstance(snd, (list, tuple)):          # several variants: pick one at random
            snd = random.choice(snd) if snd else None
        self._play_spatial(snd, vol, self._pan_from_dx(dx))

    # ------------------------------------------------------------------
    # Fire ambience — looping crackle, volume follows distance to the
    # nearest active campfire / burning furnace (Minecraft-style: strong
    # up close, fades out smoothly, silent past MAX_RANGE_TILES).
    # ------------------------------------------------------------------

    # Tuned in TILES so the range stays consistent across display scales
    # (tile_size itself changes with scale — game_panel converts pixel
    # distance to tiles before calling update_fire_ambience).
    FIRE_FULL_VOLUME_TILES = 1.2   # standing this close or closer = max volume
    FIRE_MAX_RANGE_TILES   = 7.0   # completely inaudible past this distance
    FIRE_VOLUME_SMOOTH_RATE = 4.0  # how fast volume chases its target (per second) —
                                    # avoids a per-frame snap that reads as a stutter
                                    # when walking steadily toward/away from a fire.

    # Same falloff SHAPE as fire, tuned separately for a one-shot mob
    # sound rather than a continuous ambient loop: a bit more generous
    # on both ends, since a single bleat needs to still read as audible
    # even a little further off, not just up in your face.
    SHEEP_FULL_VOLUME_TILES = 2.0
    SHEEP_MAX_RANGE_TILES   = 10.0
    COW_FULL_VOLUME_TILES   = 2.0
    COW_MAX_RANGE_TILES     = 12.0   # a moo carries a bit farther than a bleat

    @staticmethod
    def _distance_falloff(distance_tiles: float, full_volume_tiles: float,
                           max_range_tiles: float) -> float:
        """0.0-1.0 volume for a given distance in tiles, given this
        source's own (full_volume, max_range) tuning. Eased (not linear)
        so it doesn't have a hard-edged "sound just cuts off" feeling at
        the range boundary — full volume up close, quick initial
        falloff, then a gentle tail into silence. Shared by every
        distance-attenuated sound (fire, sheep, and anything future) —
        see _fire_falloff / play_sheep_idle / play_sheep_hurt for the
        per-sound wrappers that supply their own tuning."""
        if distance_tiles <= full_volume_tiles:
            return 1.0
        if distance_tiles >= max_range_tiles:
            return 0.0
        span = max_range_tiles - full_volume_tiles
        t = (distance_tiles - full_volume_tiles) / span
        return (1.0 - t) ** 2

    @classmethod
    def _fire_falloff(cls, distance_tiles: float) -> float:
        return cls._distance_falloff(distance_tiles, cls.FIRE_FULL_VOLUME_TILES,
                                      cls.FIRE_MAX_RANGE_TILES)

    def _apply_fire_channel_volume(self):
        """Push self._fire_volume (0.0-1.0, already distance-attenuated)
        scaled by the global sfx volume onto the actual channel. Safe to
        call even if nothing is playing yet or the channel failed to
        reserve — every step is wrapped."""
        if self._fire_channel is None:
            return
        try:
            v = self._fire_volume * self._sfx_volume
            l, r = self._pan_gains(self._fire_pan)
            self._fire_channel.set_volume(v * l, v * r)
        except Exception:
            pass

    def update_fire_ambience(self, dt: float, nearest_distance_tiles: float | None,
                             dx_tiles: float = 0.0):
        """
        Call once per frame with the distance (in TILES) from the player
        to the nearest currently-active campfire or burning furnace, or
        None if there isn't one in range / active at all right now.

        Handles everything: starting the loop the first time a fire is
        ever in range, smoothly ramping volume up as you approach and
        down as you leave, and stopping playback entirely once volume
        has faded all the way to silence (rather than leaving a
        0-volume channel looping forever in the background).
        """
        if self.sfx_fire is None or self._fire_channel is None:
            return

        target = 0.0 if nearest_distance_tiles is None else self._fire_falloff(nearest_distance_tiles)
        # Pan follows the nearest fire's side (smoothed like the volume, so
        # walking past a campfire sweeps the sound across smoothly).
        if nearest_distance_tiles is not None:
            self._fire_pan += (self._pan_from_dx(dx_tiles) - self._fire_pan) * min(1.0, 8.0 * dt)

        # Smoothly chase the target rather than snapping straight to it —
        # frame-rate independent exponential approach (dt-scaled), so it
        # feels the same at 30fps or 60fps and never overshoots.
        if target != self._fire_volume:
            rate = min(1.0, self.FIRE_VOLUME_SMOOTH_RATE * dt)
            self._fire_volume += (target - self._fire_volume) * rate
            if abs(target - self._fire_volume) < 0.003:
                self._fire_volume = target   # snap the last tiny sliver — avoids
                                              # an endless asymptotic crawl that
                                              # never quite reaches 0 or 1.

        # Start the loop lazily, only once actually needed — no point
        # having it loop silently in the background the entire time
        # there's no fire anywhere near the player.
        if self._fire_volume > 0.0 and not self._fire_playing:
            try:
                self._fire_channel.play(self.sfx_fire, loops=-1)
                self._fire_playing = True
            except Exception:
                pass

        self._apply_fire_channel_volume()

        # Once fully faded out, actually stop the channel instead of
        # leaving a 0-volume loop running forever — cheaper, and means
        # the very next time a fire comes back in range it restarts the
        # crackle from the beginning rather than resuming mid-loop from
        # wherever it silently was.
        if self._fire_volume <= 0.0 and self._fire_playing:
            try:
                self._fire_channel.stop()
            except Exception:
                pass
            self._fire_playing = False

    def stop_fire_ambience(self):
        """Hard-stop the fire loop immediately (e.g. game over, respawn,
        leaving to the main menu) instead of letting it fade out."""
        self._fire_volume = 0.0
        if self._fire_channel is not None and self._fire_playing:
            try:
                self._fire_channel.stop()
            except Exception:
                pass
        self._fire_playing = False

    # ------------------------------------------------------------------
    # Minecart ambience -- the rolling rattle (assets/sound/minecart1.wav), looped while a cart
    # moves. Minecraft-style: loudness follows how fast the cart goes AND how far away it is,
    # it is panned toward its side, fades in as the cart sets off and out as it stops. Like the
    # fire, many carts share one loop: the one that is loudest to the player's ears wins.
    # ------------------------------------------------------------------
    CART_FULL_VOLUME_TILES  = 2.0     # this close or closer = full loudness
    CART_MAX_RANGE_TILES    = 14.0    # silent beyond this
    CART_SLOWEST_LEVEL      = 0.30    # share of the volume a cart that has just started has
    CART_VOLUME_SMOOTH_RATE = 6.0     # how fast the volume chases its target (per second)

    @classmethod
    def cart_loudness(cls, distance_tiles: float, speed_ratio: float) -> float:
        """0..1 loudness of a cart `distance_tiles` away rolling at `speed_ratio` (0..1) of its
        top speed -- a cart that has just set off is quiet, one at full speed is loud."""
        if speed_ratio <= 0.0:
            return 0.0
        level = cls.CART_SLOWEST_LEVEL + (1.0 - cls.CART_SLOWEST_LEVEL) * min(1.0, speed_ratio)
        return level * cls._distance_falloff(distance_tiles, cls.CART_FULL_VOLUME_TILES,
                                             cls.CART_MAX_RANGE_TILES)

    def _cart_channel_alive(self) -> bool:
        ch = self._cart_channel
        if ch is None:
            return False
        try:
            return bool(ch.get_busy()) and ch.get_sound() is self.sfx_minecart_loop
        except Exception:
            return False

    def update_minecart_ambience(self, dt: float, nearest_distance_tiles: float | None,
                                 dx_tiles: float = 0.0, speed_ratio: float = 0.0):
        """Call once per frame. `nearest_distance_tiles`: distance to the cart that sounds loudest
        (None = no cart is rolling). `speed_ratio`: that cart's speed, 0..1 of its top speed.
        Starts the loop when needed, keeps its volume / pan following the cart and stops the
        channel once it has faded out (no silent loop left running in the background)."""
        if self.sfx_minecart_loop is None:
            return
        if nearest_distance_tiles is None or speed_ratio <= 0.0:
            # The cart has stopped: cut the sound at once (no fade-out tail).
            if self._cart_playing or self._cart_volume > 0.0:
                self.stop_minecart_ambience()
            return
        else:
            target = self.cart_loudness(nearest_distance_tiles, speed_ratio)
            self._cart_pan += (self._pan_from_dx(dx_tiles) - self._cart_pan) * min(1.0, 10.0 * dt)
        if target <= 0.0:
            self.stop_minecart_ambience()               # out of earshot: silent at once
            return
        if target != self._cart_volume:
            # quick rise when the cart sets off / comes closer, but it never lingers when
            # the target drops (the stop case above is handled instantly)
            rate = self.CART_VOLUME_SMOOTH_RATE * (1.0 if target > self._cart_volume else 2.5)
            self._cart_volume += (target - self._cart_volume) * min(1.0, rate * dt)
            if abs(target - self._cart_volume) < 0.003:
                self._cart_volume = target
        if self._cart_volume > 0.0 and not self._cart_channel_alive():
            try:
                self._cart_channel = self.sfx_minecart_loop.play(loops=-1)
            except Exception:
                self._cart_channel = None
            self._cart_playing = self._cart_channel is not None
        if self._cart_channel is not None and self._cart_playing:
            try:
                v = self._cart_volume * self._sfx_volume
                l, r = self._pan_gains(self._cart_pan)
                self._cart_channel.set_volume(min(1.0, v * l), min(1.0, v * r))
            except Exception:
                pass
        if self._cart_volume <= 0.0 and self._cart_playing:
            self.stop_minecart_ambience()

    def stop_minecart_ambience(self):
        """Silence the rolling loop at once (pause, game over, menu)."""
        self._cart_volume = 0.0
        if self._cart_channel is not None and self._cart_playing:
            try:
                self._cart_channel.stop()
            except Exception:
                pass
        self._cart_channel = None
        self._cart_playing = False

    # ------------------------------------------------------------------
    # Portal hum -- portal_hum_loop.wav, looped quietly while a Cursed-Skull gate
    # is open near the player. Like the fire / cart loops it uses one channel whose
    # volume and pan are re-set every frame; unlike them it is deliberately quiet
    # (PORTAL_HUM_LEVEL) so it sits *under* the one-shot portal_open swell rather
    # than competing with it, and fades out with distance.
    # ------------------------------------------------------------------
    PORTAL_HUM_FULL_VOLUME_TILES = 2.5    # this close or closer = loudest
    PORTAL_HUM_MAX_RANGE_TILES   = 12.0   # completely inaudible past this
    PORTAL_HUM_LEVEL             = 0.55   # the loop itself is quiet -- never the main event
    PORTAL_HUM_SMOOTH_RATE       = 4.0    # how fast volume chases its target (per second)

    def _portal_channel_alive(self) -> bool:
        ch = self._portal_channel
        if ch is None:
            return False
        try:
            return bool(ch.get_busy()) and ch.get_sound() is self.sfx_portal_hum
        except Exception:
            return False

    def update_portal_ambience(self, dt: float, nearest_distance_tiles: float | None,
                               dx_tiles: float = 0.0):
        """Call once per frame. `nearest_distance_tiles`: distance (in TILES) to the nearest
        open gate, or None when none is open / in range. Starts the hum lazily, fades it in /
        out with distance and pan, and stops the channel once it has faded to silence."""
        if self.sfx_portal_hum is None:
            return
        if nearest_distance_tiles is None:
            self.stop_portal_ambience()
            return

        self._portal_pan += (self._pan_from_dx(dx_tiles) - self._portal_pan) * min(1.0, 8.0 * dt)
        target = self.PORTAL_HUM_LEVEL * self._distance_falloff(
            nearest_distance_tiles, self.PORTAL_HUM_FULL_VOLUME_TILES,
            self.PORTAL_HUM_MAX_RANGE_TILES)
        if target <= 0.0:
            self.stop_portal_ambience()              # out of earshot: silent at once
            return

        if target != self._portal_volume:
            self._portal_volume += (target - self._portal_volume) * \
                min(1.0, self.PORTAL_HUM_SMOOTH_RATE * dt)
            if abs(target - self._portal_volume) < 0.003:
                self._portal_volume = target

        if self._portal_volume > 0.0 and not self._portal_channel_alive():
            try:
                self._portal_channel = self.sfx_portal_hum.play(loops=-1)
            except Exception:
                self._portal_channel = None
            self._portal_playing = self._portal_channel is not None
        if self._portal_channel is not None and self._portal_playing:
            try:
                v = self._portal_volume * self._sfx_volume
                l, r = self._pan_gains(self._portal_pan)
                self._portal_channel.set_volume(min(1.0, v * l), min(1.0, v * r))
            except Exception:
                pass
        if self._portal_volume <= 0.0 and self._portal_playing:
            self.stop_portal_ambience()

    def stop_portal_ambience(self):
        """Silence the gate hum at once (pause, game over, menu, gate closed)."""
        self._portal_volume = 0.0
        if self._portal_channel is not None and self._portal_playing:
            try:
                self._portal_channel.stop()
            except Exception:
                pass
        self._portal_channel = None
        self._portal_playing = False

    # ------------------------------------------------------------------
    # Lava sounds: random bubble pops (see play_at("lava_pop")), no ambient loop.
    # ------------------------------------------------------------------
    LAVA_MAX_RANGE_TILES = 11.0     # lava farther than this makes no sound (pops are skipped)

    def update_lava_ambience(self, dt: float, nearest_distance_tiles=None, dx_tiles: float = 0.0):
        """Kept so callers need no change; there is no lava loop to update any more."""

    def stop_lava_ambience(self):
        """Kept so callers need no change; there is no lava loop to stop any more."""

    def play_lava_bucket(self):
        """A bucket scooping up or pouring out lava (thick molten gurgle)."""
        if self.sfx_lava_bucket is not None:
            try: self.sfx_lava_bucket.play()
            except Exception: pass

    def play_lava_hiss(self):
        """Non-positional hiss (e.g. you put yourself out in water)."""
        if self.sfx_lava_hiss is not None:
            try: self.sfx_lava_hiss.play()
            except Exception: pass

    def play_lava_burn(self):
        """Non-positional sizzle (you catch fire / take burn damage)."""
        if self.sfx_lava_burn is not None:
            try: self.sfx_lava_burn.play()
            except Exception: pass

    # ------------------------------------------------------------------
    # Sheep sounds — one-shot, distance-attenuated (see
    # _distance_falloff above), NOT a continuously-adjusted channel like
    # the fire loop: each call is a single discrete play (an idle
    # bleat, or a yelp when hit), so volume only needs computing once,
    # at the moment it's triggered. game_panel.py decides WHEN to call
    # these (a per-sheep random timer for idle sounds — see sheep.py —
    # the combat hit for hurt); this just decides how loud, given how
    # far away it was at that moment.
    #
    # Uses the Channel returned by play() rather than Sound.set_volume()
    # — the latter would set sfx_sheep_idle/hurt's DEFAULT volume
    # globally, so two sheep at different distances bleating in the
    # same frame would stomp on each other's volume. Per-channel volume
    # keeps each play independent.
    # ------------------------------------------------------------------

    def _play_one_shot_positional(self, sound, distance_tiles: float,
                                   full_volume_tiles: float, max_range_tiles: float,
                                   dx_tiles: float = 0.0):
        if sound is None:
            return
        vol = self._distance_falloff(distance_tiles, full_volume_tiles, max_range_tiles)
        if vol <= 0.0:
            return   # inaudible from here — not worth spending a channel on
        self._play_spatial(sound, vol, self._pan_from_dx(dx_tiles))

    def play_sheep_idle(self, distance_tiles: float, dx_tiles: float = 0.0):
        """A sheep's occasional ambient bleat. Call with its distance
        from the player, in tiles, at the moment it triggers (dx_tiles =
        how far to the right of the player it is, negative = left)."""
        self._play_one_shot_positional(self.sfx_sheep_idle, distance_tiles,
                                        self.SHEEP_FULL_VOLUME_TILES,
                                        self.SHEEP_MAX_RANGE_TILES, dx_tiles)

    VILLAGER_VOICE_FULL_TILES = 3.0
    VILLAGER_VOICE_MAX_RANGE_TILES = 9.0

    def play_villager_huh(self, female: bool, distance_tiles: float, dx_tiles: float = 0.0):
        """A villager's "huh?" -- random take of the right gender, quieter with distance."""
        key = "female" if female else "male"
        takes = self._villager_voices.get(key) or self._villager_voices.get("male" if female else "female")
        if not takes:
            return
        choices = [t for t in takes if t is not self._villager_voice_last.get(key)] or takes
        snd = random.choice(choices)
        self._villager_voice_last[key] = snd
        self._play_one_shot_positional(snd, distance_tiles,
                                        self.VILLAGER_VOICE_FULL_TILES,
                                        self.VILLAGER_VOICE_MAX_RANGE_TILES, dx_tiles)

    # A bell is heard at full volume this close, and never quieter than
    # BELL_MIN_VOLUME anywhere inside the area it covers -- so a bell on the
    # far side of a village is still clearly audible at the edge of it.
    BELL_FULL_VOLUME_TILES = 3.0
    BELL_MIN_VOLUME = 0.3

    def play_bell(self, distance_tiles: float, radius_tiles: float,
                  in_area: bool = True, dx_tiles: float = 0.0):
        """Ring a bell. `radius_tiles` is how far its sound carries (for a
        village bell: just far enough to cover the whole village -- see
        VillageManager.bell_area); `in_area` is False when the listener is
        outside that area, which makes it inaudible. Within the area the
        volume eases from full (close to the bell) down to BELL_MIN_VOLUME
        at the very edge, so the whole area hears it but nothing beyond."""
        snd = self.sfx_bell
        if snd is None:
            return
        if distance_tiles <= self.BELL_FULL_VOLUME_TILES:
            vol = 1.0
        elif not in_area or distance_tiles >= radius_tiles:
            vol = 0.0 if not in_area else self.BELL_MIN_VOLUME
        else:
            span = max(0.001, radius_tiles - self.BELL_FULL_VOLUME_TILES)
            t = (distance_tiles - self.BELL_FULL_VOLUME_TILES) / span
            vol = 1.0 - t * (1.0 - self.BELL_MIN_VOLUME)
        if vol <= 0.0:
            return
        self._play_spatial(snd, vol, self._pan_from_dx(dx_tiles))

    def play_sheep_hurt(self, distance_tiles: float, dx_tiles: float = 0.0):
        """A sheep's hurt sound when hit. Same distance model as
        play_sheep_idle — in practice this is nearly always melee
        range (at or near full volume), since it only fires on a
        successful hit, but it's still computed rather than hardcoded
        for consistency (and in case a ranged weapon shows up later)."""
        self._play_one_shot_positional(self.sfx_sheep_hurt, distance_tiles,
                                        self.SHEEP_FULL_VOLUME_TILES,
                                        self.SHEEP_MAX_RANGE_TILES, dx_tiles)

    def play_cow_idle(self, distance_tiles: float, dx_tiles: float = 0.0):
        """A cow's occasional ambient moo (also played when it is milked). Same
        distance model as play_sheep_idle."""
        self._play_one_shot_positional(self.sfx_cow_idle, distance_tiles,
                                        self.COW_FULL_VOLUME_TILES,
                                        self.COW_MAX_RANGE_TILES, dx_tiles)

    def play_cow_hurt(self, distance_tiles: float, dx_tiles: float = 0.0):
        """A cow's hurt sound when hit. Same distance model as play_sheep_hurt."""
        self._play_one_shot_positional(self.sfx_cow_hurt, distance_tiles,
                                        self.COW_FULL_VOLUME_TILES,
                                        self.COW_MAX_RANGE_TILES, dx_tiles)

    CHICKEN_FULL_VOLUME_TILES = 1.5
    CHICKEN_MAX_RANGE_TILES   = 9.0    # a cluck is small: it does not carry far

    def play_chicken_idle(self, distance_tiles: float, dx_tiles: float = 0.0):
        """A chicken's ambient cluck (one of the three calm clips, at random)."""
        if not self.sfx_chicken_idle:
            return
        self._play_one_shot_positional(random.choice(self.sfx_chicken_idle), distance_tiles,
                                        self.CHICKEN_FULL_VOLUME_TILES,
                                        self.CHICKEN_MAX_RANGE_TILES, dx_tiles)

    def play_chicken_hurt(self, distance_tiles: float, dx_tiles: float = 0.0):
        """A chicken's squawk when hit."""
        self._play_one_shot_positional(self.sfx_chicken_hurt, distance_tiles,
                                        self.CHICKEN_FULL_VOLUME_TILES,
                                        self.CHICKEN_MAX_RANGE_TILES, dx_tiles)

    def play_animal_idle(self, kind: str, distance_tiles: float, dx_tiles: float = 0.0):
        """Idle sound of a passive animal by its SOUND_KIND ('sheep' / 'cow' / 'chicken')."""
        if kind == "cow":
            self.play_cow_idle(distance_tiles, dx_tiles)
        elif kind == "chicken":
            self.play_chicken_idle(distance_tiles, dx_tiles)
        else:
            self.play_sheep_idle(distance_tiles, dx_tiles)

    def play_animal_hurt(self, kind: str, distance_tiles: float, dx_tiles: float = 0.0):
        """Hurt sound of a passive animal by its SOUND_KIND ('sheep' / 'cow' / 'chicken')."""
        if kind == "cow":
            self.play_cow_hurt(distance_tiles, dx_tiles)
        elif kind == "chicken":
            self.play_chicken_hurt(distance_tiles, dx_tiles)
        else:
            self.play_sheep_hurt(distance_tiles, dx_tiles)

    # ------------------------------------------------------------------
    # Public: call every frame from game_panel.update()
    # ------------------------------------------------------------------

    def update(self, dt: float):
        """
        Must be called once per frame with the elapsed time in seconds.
        Handles the 10-second breath pause then restarts the current track.
        """
        if self._current_zone is None:
            return

        if self._in_breath:
            # Counting down the silence gap
            self._breath_t -= dt
            if self._breath_t <= 0.0:
                self._start_music(self._current_zone)
        else:
            # Check whether the track just finished
            if not pygame.mixer.music.get_busy():
                self._in_breath = True
                self._breath_t  = self.BREATH

    # ------------------------------------------------------------------
    # SFX helpers (unchanged)
    # ------------------------------------------------------------------

    def play_bow_shoot(self):
        """The player releasing an arrow."""
        if self.sfx_bow_shoot is not None:
            try: self.sfx_bow_shoot.play()
            except Exception: pass

    def play_spell(self, name: str):
        snd = self.sfx_spells.get(name)
        if snd is not None:
            try:
                snd.set_volume(self._sfx_volume)
                snd.play()
            except Exception: pass

    def play_swing(self):
        if self.sfx_swing is not None:
            try: self.sfx_swing.play()
            except Exception: pass

    def play_damage(self):
        if self.sfx_damage is not None:
            try: self.sfx_damage.play()
            except Exception: pass

    def play_hitmonster(self):
        if self.sfx_hitmonster is not None:
            try: self.sfx_hitmonster.play()
            except Exception: pass

    def play_gameover(self):
        if self.sfx_gameover is not None:
            try: self.sfx_gameover.play()
            except Exception: pass

    def play_pickup(self):
        if self.sfx_pickup is not None:
            try: self.sfx_pickup.play()
            except Exception: pass

    def play_treasure(self):
        if self.sfx_treasure is not None:
            try: self.sfx_treasure.play()
            except Exception: pass

    def play_door(self):
        if self.sfx_door is not None:
            try: self.sfx_door.play()
            except Exception: pass

    def play_fanfare(self):
        if self.sfx_fanfare is not None:
            try: self.sfx_fanfare.play()
            except Exception: pass

    def play_break(self):
        """Hit sound for attacking a breakable wall/floor/tree/etc. —
        played on every hit, not just the one that finishes the break."""
        if self.sfx_break is not None:
            try: self.sfx_break.play()
            except Exception: pass

    def play_item_break(self):
        """Played when a tool or armor piece wears out and breaks, or a held
        torch burns out (Minecraft's item-break sound). Separate from
        play_break(), which is the per-hit sound for breaking blocks."""
        if self.sfx_item_break is not None:
            try: self.sfx_item_break.play()
            except Exception: pass

    def play_place(self):
        """Played once whenever a block/object (wall, floor tile, torch,
        chest, rail, station, door, ...) is successfully placed down."""
        if self.sfx_place is not None:
            try: self.sfx_place.play()
            except Exception: pass

    def play_drink(self):
        """Gulp sound for drinking a potion."""
        if self.sfx_drink is not None:
            try: self.sfx_drink.play()
            except Exception: pass

    def play_splash(self):
        """Water splash: a bucket scooping up or pouring out water."""
        if self.sfx_splash is not None:
            try: self.sfx_splash.play()
            except Exception: pass

    def play_open_inventory(self):
        """Played when the player's inventory is opened."""
        if self.sfx_open_inv is not None:
            try: self.sfx_open_inv.play()
            except Exception: pass