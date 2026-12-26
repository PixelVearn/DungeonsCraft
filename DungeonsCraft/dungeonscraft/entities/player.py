from pathlib import Path

import math
import pygame

from dungeonscraft.core.skin import load_frames, load_image   # the hero's art, eye whites marked for the skin editor
from dungeonscraft.core import combat
from dungeonscraft.core import skin
from dungeonscraft.entities.entity import LivingEntity, hitbox_size, tile_px
from dungeonscraft.entities import hurt_anim


# ── Tool tiers in the swing animations ──────────────────────────────────
# The hand-drawn sword / axe / pickaxe swing frames show the IRON tools: the blade, axe head and
# pick head are drawn in two near-white colours -- and so are the white "swish" arcs that trail the
# swing. Wood and stone tools reuse the very same frames: only the TOOL pixels get the palette of
# the tier (built once in _load_sprites, no extra image files); the swish stays the original white.
# Edit the colours here to restyle a tier.
_TOOL_WHITE_MAIN  = (255, 255, 255)        # iron: blade / head
_TOOL_WHITE_SHADE = (231, 232, 233)        # iron: shaded edge
TOOL_TIER_PALETTES = {
    "wood":  {_TOOL_WHITE_MAIN: (190, 142, 84),  _TOOL_WHITE_SHADE: (156, 112, 62)},
    "stone": {_TOOL_WHITE_MAIN: (156, 160, 168), _TOOL_WHITE_SHADE: (112, 116, 126)},
    # gold: the golden sword's inventory-icon blade colours (pale gold + darker gold edge)
    "gold":  {_TOOL_WHITE_MAIN: (255, 237, 135), _TOOL_WHITE_SHADE: (232, 190, 73)},
}

# The sword's hilt in the swing frames is a 1x3 dark-red guard band at the root of the blade. The
# wooden sword gets the brown hilt colour its inventory icon has (same as the stone/iron/gold swords'
# icons) instead; tiers not listed here keep the original guard.
_SWORD_GUARD_ORIG = (99, 16, 8)
TOOL_TIER_GUARD = {
    "wood": (129, 66, 25),
}

# Which white pixels of a swing frame are SWISH (kept white) and which are the TOOL (recoloured).
# Per kind and direction, one rule per animation frame (None = the frame has no swish: every white
# pixel is the tool). Rules:
#   ("xmin", n)  white pixels with x >= n are swish        ("xmax", n)  x <= n are swish
#   ("ymax", n)  white pixels with y <= n are swish
#   ("match", i) only white pixels that are ALSO white at the same spot in frame i of that
#                direction (the last frame, drawn without swish) are the tool
_SWISH_RULES = {
    "sword": {
        "down":  [None, ("xmin", 7), None],
        "up":    [None, ("xmax", 8), None],
        "left":  [("ymax", 10), ("ymax", 10), None],
        "right": [("ymax", 10), ("ymax", 10), None],
    },
    "axe": {
        "down":  [None, ("match", 2), None],
        "up":    [None, ("match", 2), None],
        "left":  [("ymax", 11), ("ymax", 11), None],
        "right": [("ymax", 11), ("ymax", 11), None],
    },
    "pickaxe": {
        "down":  [None, ("match", 2), None],
        "up":    [None, ("match", 2), None],
        "left":  [None, ("match", 2), None],
        "right": [None, ("match", 2), None],
    },
}


def _is_iron_white(c) -> bool:
    return c.a > 0 and (c.r, c.g, c.b) in (_TOOL_WHITE_MAIN, _TOOL_WHITE_SHADE)


def _tint_tool(surf: pygame.Surface, tier: str, rule=None, ref: pygame.Surface | None = None,
               guard: tuple | None = None) -> pygame.Surface:
    """Copy of an (unscaled) iron swing frame with the TOOL recoloured for `tier`. `rule` (see
    _SWISH_RULES; `ref` = the frame a "match" rule compares against) says which white pixels are
    swish and stay white. The player's eye whites share the iron-white colour too, so a pixel
    touching a blue pupil is always left alone. `guard` (sword only) recolours the dark-red hilt
    band touching the blade."""
    pal = TOOL_TIER_PALETTES[tier]
    out = surf.copy()
    w, h = surf.get_size()
    tool_px = set()
    for y in range(h):
        for x in range(w):
            c = surf.get_at((x, y))
            repl = pal.get((c.r, c.g, c.b)) if c.a else None
            if repl is None:
                continue
            if rule is not None:                       # swish pixels keep the original white
                kind, n = rule
                if kind == "xmin" and x >= n:
                    continue
                if kind == "xmax" and x <= n:
                    continue
                if kind == "ymax" and y <= n:
                    continue
                if kind == "match" and not (ref is not None and _is_iron_white(ref.get_at((x, y)))):
                    continue
            eye = False
            for dy in (-1, 0, 1):
                for dx in (-1, 0, 1):
                    xx, yy = x + dx, y + dy
                    if 0 <= xx < w and 0 <= yy < h:
                        p = surf.get_at((xx, yy))
                        if p.a and p.b > 170 and p.r < 80:
                            eye = True
            if not eye:
                out.set_at((x, y), (*repl, c.a))
                tool_px.add((x, y))
    if guard is not None:
        for y in range(h):
            for x in range(w):
                c = surf.get_at((x, y))
                if c.a and (c.r, c.g, c.b) in (_SWORD_GUARD_ORIG, skin.GUARD_MARK) and any(
                        (x + dx, y + dy) in tool_px for dx in (-1, 0, 1) for dy in (-1, 0, 1)):
                    out.set_at((x, y), (*guard, c.a))
    return out


class Player(LivingEntity):
    # Player handles:
    # - reading keyboard input
    # - moving the player rect
    # - stopping movement when colliding with solid tiles
    # - choosing an animation frame based on direction
    def __init__(self, pos_px, tile_size: int, assets_dir: Path, scale: int = 1):
        self.assets_dir = assets_dir   # kept for rescale() — see there
        sprite_x, sprite_y = pos_px

        hb_w, hb_h = hitbox_size((0.45, 0.30), tile_size, scale)
        center_x = sprite_x + tile_size // 2
        bottom_y = sprite_y + tile_size
        hitbox_x = center_x - hb_w // 2
        hitbox_y = bottom_y - hb_h

        super().__init__(hitbox_x, hitbox_y, tile_size, scale, max_hp=10)
        self.rect = pygame.Rect(0, 0, hb_w, hb_h)
        self.rect.midbottom = (center_x, bottom_y)
        self.pos.update(self.rect.topleft)

        # Hunger — Minecraft's own 20-point/10-icon scale (kept
        # independent of this game's smaller 10-point/5-heart HP scale;
        # see the matching food-value choice in game_panel._eat_food).
        # Real Minecraft drains hunger from an "exhaustion" total built
        # up out of many small actions (jumping, attacking, mining,
        # sprinting, ...); this is a deliberately simplified version
        # that only tracks continuous movement — by far the biggest
        # real contributor and the simplest to reason about — see
        # _tick_hunger below for the full behaviour.
        self.hunger = self.max_hunger = 20
        self.HUNGER_DRAIN_WALK_INTERVAL_S = 35.0   # -1 hunger point per this many seconds spent walking
        self.HUNGER_DRAIN_RUN_INTERVAL_S  = 17.5   # sprinting drains twice as fast
        self._hunger_drain_t = 0.0
        self.HUNGER_REGEN_THRESHOLD  = 16   # >= 8 of 10 icons before natural HP regen kicks in
        self.HUNGER_REGEN_INTERVAL_S = 4.0  # heal 1 hp per this many seconds (matches MC's own ~4s tick)
        self._hunger_regen_t = 0.0
        self.STARVE_DAMAGE_INTERVAL_S = 4.0
        self._starve_t = 0.0
        # Starving at 1 HP: instead of sitting at 1 HP forever, a death countdown runs.
        # Eating (hunger > 0) or healing above 1 HP stops it and resets it.
        self.STARVE_DEATH_COUNTDOWN_S = 20.0
        self._starve_death_t = self.STARVE_DEATH_COUNTDOWN_S
        # Set True for one frame when starvation damage actually lands
        # (i.e. take_damage() returned True — respawn protection didn't block it).
        # Combat damage plays its hit sound at the call site in
        # game_panel.py (it already knows the moment it happens); this
        # starvation tick happens entirely inside update(), with no
        # caller watching it land, so there was nowhere for that sound
        # to fire from — game_panel.py checks and clears this flag once
        # per frame right after calling player.update() to cover it.
        self._just_starved = False

        # Sleeping in a bed (see game_panel._enter_sleep/_wake_up,
        # triggered from _interact_bed). While True: locked in place
        # and in the down-facing idle pose (enforced in update() below
        # every frame, not just once on entry, so nothing else can
        # override direction/animation mid-sleep), movement/combat/
        # interaction all frozen at the call sites that check it.
        # Hunger still ticks normally while sleeping — see update()
        # below — only control is frozen, not survival needs.
        self.sleeping = False
        self.SLEEP_DRAW_Y_OFFSET_RATIO = 0.36   # see get_draw_pos's sleeping branch
        # Accelerated healing while resting in bed (day or night) — see
        # _tick_bed_rest_heal. Faster than passive regen's 4.0s/point
        # (HUNGER_REGEN_INTERVAL_S above) since this is a deliberate
        # "spend hunger to recover" action, not a background effect.
        self.BED_REST_HEAL_INTERVAL_S = 2.0
        self._bed_rest_heal_t = 0.0
        # Real Minecraft rule: can't sprint at 6 hunger or below (3 of
        # 10 drumsticks) — enforced in update(), not here; this is just
        # the threshold value.
        self.SPRINT_MIN_HUNGER = 6

        # Speed in pixels/sec. Tuned for 16x16 tiles.
        self.speed = 96 * max(1, scale)

        # NO hit-based invincibility: being hit never makes you immune to the next hit.
        # How often something can hurt you is the ATTACKER's business (its own cooldown).
        # The only protection is the explicit respawn grace (game_panel sets `_protect_t`).
        self._protect_t = 0.0        # >0: respawn protection -- take_damage() is refused
        # Hits are shown with particles (queued here, spawned by game_panel), not by
        # blinking / fading the sprite.
        self.hit_fx: list = []       # [(amount, attacker)] waiting for game_panel to spawn particles
        self._hurt_start_ms = None   # when the current hit flinch began (hurt_anim.py)
        # "Paralysis": seconds left during which a swing can't be started, set when a mob hits us
        # (see hit_stun / core/combat.HIT_STUN_PLAYER_S). We can still walk -- only attacking is locked.
        self.stun_t = 0.0

        # Attack tuning (in seconds)
        self.attack_frame_time = 0.09
        self.attack_cooldown = 0.25
        self.attack_damage = 1          # bare-hand damage per hit (weapons/tools override it in GamePanel)

        # ── Energy (stamina), Minicraft-style ─────────────────────────────
        # Every swing costs ENERGY_ATTACK_COST. Energy only refills once
        # ENERGY_REGEN_DELAY_S has passed since the last swing, and when it hits
        # 0 you are "exhausted": no swinging again until ENERGY_RESUME_AT is back.
        # Together that stops the attack button being spammed forever.
        # max_energy 10 = 5 HUD icons (2 points each, like the hearts).
        self.max_energy = 10
        self.energy = float(self.max_energy)
        self.ENERGY_ATTACK_COST = 1.0
        self.ENERGY_REGEN_DELAY_S = 0.5
        self.ENERGY_REGEN_PER_S = 3.0
        self.ENERGY_RESUME_AT = 2.0
        # Swimming is tiring (see swim.py): moving in water drains energy and pauses
        # regeneration; a swing in water costs double.
        self.ENERGY_SWIM_DRAIN_PER_S = 0.8      # energy lost per second spent MOVING in water
        self.ENERGY_SWIM_ATTACK_MULT = 2.0      # attack cost multiplier while swimming
        # Placing blocks costs energy too; wall blocks (rock, stone, smooth rock, wood, obsidian)
        # cost double.
        self.ENERGY_PLACE_COST = 1.0
        self.ENERGY_PLACE_WALL_MULT = 2.0
        self.PLACE_WALL_ITEMS = frozenset({"rock", "stone", "smooth_stone", "wood_block", "obsidian", "crimson_wall", "smooth_nether_rock", "nether_rock", "fortress_wall"})
        # An action (swing or placement) that drains the last of your energy is pure
        # overexertion: it costs this many extra hunger points (20-point scale).
        self.HUNGER_EXHAUSTED_ACTION_COST = 1
        # Sprinting burns energy too; with none left you can only walk until it refills.
        self.ENERGY_SPRINT_DRAIN_PER_S = 1.2        # sprinting on land
        self.ENERGY_SWIM_SPRINT_DRAIN_PER_S = 2.4   # sprinting while swimming (much hungrier)
        self._swim_moving = False               # set by update(): moved this frame while swimming
        self._sprinting = False                 # set by update(): sprinted this frame
        self._energy_delay_t = 0.0
        self._energy_exhausted = False
        self.energy_denied_t = 0.0      # > 0 for a moment after a swing was refused (HUD flashes)
        self._attack_t = 0.0
        self._attack_i = 0
        self._attack_cd_t = 0.0
        self.attacking = False
        self.attack_dir = "down"          # which of the 4 sprites the swing is drawn with
        self.attack_damage_applied = False
        # Free aim (360 degrees, like the arena fighters): GamePanel sets `aim_angle` every frame
        # from the mouse (radians, screen space: 0 = right, pi/2 = down). A swing locks the angle it
        # started at in `attack_angle`; where it lands is a cone around that angle (attack_sector),
        # and `attack_dir` is only the nearest of the 4 sprite directions, for the picture.
        # None = nobody has aimed yet -> aim along the way the sprite is facing.
        self.aim_angle: float | None = None
        self.attack_angle = math.pi / 2

        # Which weapon animation to use for the current/next attack.
        # "sword" | "axe" | "pickaxe" | "empty" — set by game_panel from the held hotbar item
        # right before start_attack() is called, so the swing always matches
        # whatever's actually equipped.
        self.held_kind = "empty"
        # Which weapon the swing shape comes from (core/combat.WEAPON_HITBOXES): set by game_panel
        # every frame from the held item ("sword" / "axe" / "pickaxe" / "shovel" / "hoe" / "fist"),
        # then LOCKED into attack_weapon when a swing starts so changing slot mid-swing can't
        # reshape it.
        self.weapon_kind = "fist"
        self.attack_weapon = "fist"
        # "wood" | "stone" | anything else (iron, gold ...) = the original iron-looking swing.
        # Set by game_panel together with held_kind.
        self.held_tier = "iron"

        # Placing animation — short empty-hand motion played when placing a
        # block in sandbox mode (RMB). Reuses the empty-hand frames but is
        # tracked separately from attacking so the two can't fight over state.
        self.casting = False          # spell cast: empty-hand motion, no swing until it ends
        self._cast_t = 0.0
        self._cast_i = 0
        self.placing = False
        self._place_t = 0.0
        self._place_i = 0
        self.place_anim_time = 0.08  # per-frame seconds, slightly snappier than attack

        # Bow pose (see gameplay/ranged.py; GamePanel drives it). While `bow_dir` is set the
        # player is drawn with the art of bow/bow_<bow_dir><bow_frame + 1>.png instead of the
        # walk / swing frame: frames 0..3 = drawing the bow, 4 = string let go. The art only has
        # the 4 facings -- the ARROW still leaves at the exact aim angle (360 degrees).
        self.bow_dir: str | None = None
        self.bow_frame = 0
        self.bow_move_mult = 1.0        # walking-speed factor while the bow is drawn

        self._anim_t = 0.0
        self._anim_i = 0
        self.walking = False        # True only on frames the player REALLY moved (drives the bow walk frames)
        self.riding = False         # sitting in a minecart: the cart moves us, not the keys (GamePanel drives it)

        # Death animation (see start_death). When HP hits 0 the 4 death
        # frames play, then the sprite fades out with the same alpha fade the
        # monsters use -- only after that does game_panel show the "You died"
        # screen. `dying` stays True until respawn_after_death resets it.
        self.dying = False
        self._death_t = 0.0
        self.death_frame_time = 0.15   # seconds per death frame
        self.death_fade_time = 0.60    # alpha fade AFTER the last death frame

        # Load 3 frames for each direction.
        # If a file is missing, load_image returns a placeholder so the game still runs.
        self._load_sprites()

    def _load_sprites(self):
        """
        (Re)load every sprite sheet at self.scale and store them into
        self.frames / self.attack_frames / self.axe_attack_frames /
        self.empty_attack_frames. Split out of __init__ so rescale() can
        call it again after changing self.scale — the player object
        itself must never be recreated (see create_player's docstring,
        a future multiplayer identity concern), so a live display-scale
        change has to reload sprites in place instead.
        """
        self.frames = {
            "down": [
                load_image(self.assets_dir / "down0.png"),
                load_image(self.assets_dir / "down1.png"),
                load_image(self.assets_dir / "down2.png"),
            ],
            "up": [
                load_image(self.assets_dir / "up0.png"),
                load_image(self.assets_dir / "up1.png"),
                load_image(self.assets_dir / "up2.png"),
            ],
            "left": [
                load_image(self.assets_dir / "left0.png"),
                load_image(self.assets_dir / "left1.png"),
                load_image(self.assets_dir / "left2.png"),
            ],
            "right": [
                load_image(self.assets_dir / "right0.png"),
                load_image(self.assets_dir / "right1.png"),
                load_image(self.assets_dir / "right2.png"),
            ],
        }

        # Attack animations (3 frames each direction).
        # Your filenames look like: $rightattmainchar1.png, $rightattmainchar2.png, $rightattmainchar3.png
        self.attack_frames = {
            "down": [
                load_image(self.assets_dir / "$downattmainchar1.png"),
                load_image(self.assets_dir / "$downattmainchar2.png"),
                load_image(self.assets_dir / "$downattmainchar3.png"),
            ],
            "up": [
                load_image(self.assets_dir / "$upattmainchar1.png"),
                load_image(self.assets_dir / "$upattmainchar2.png"),
                load_image(self.assets_dir / "$upattmainchar3.png"),
            ],
            "left": [
                load_image(self.assets_dir / "$leftattmainchar1.png"),
                load_image(self.assets_dir / "$leftattmainchar2.png"),
                load_image(self.assets_dir / "$leftattmainchar3.png"),
            ],
            "right": [
                load_image(self.assets_dir / "$rightattmainchar1.png"),
                load_image(self.assets_dir / "$rightattmainchar2.png"),
                load_image(self.assets_dir / "$rightattmainchar3.png"),
            ],
        }

        # Axe attack animations — same layout, "_axeN" suffix.
        self.axe_attack_frames = {
            "down": [
                load_image(self.assets_dir / "$downattmainchar1_axe1.png"),
                load_image(self.assets_dir / "$downattmainchar1_axe2.png"),
                load_image(self.assets_dir / "$downattmainchar1_axe3.png"),
            ],
            "up": [
                load_image(self.assets_dir / "$upattmainchar1_axe1.png"),
                load_image(self.assets_dir / "$upattmainchar1_axe2.png"),
                load_image(self.assets_dir / "$upattmainchar1_axe3.png"),
            ],
            "left": [
                load_image(self.assets_dir / "$leftattmainchar1_axe1.png"),
                load_image(self.assets_dir / "$leftattmainchar1_axe2.png"),
                load_image(self.assets_dir / "$leftattmainchar1_axe3.png"),
            ],
            "right": [
                load_image(self.assets_dir / "$rightattmainchar1_axe1.png"),
                load_image(self.assets_dir / "$rightattmainchar1_axe2.png"),
                load_image(self.assets_dir / "$rightattmainchar1_axe3.png"),
            ],
        }

        # Pickaxe swing/mining animation — "main_pickaxe_d_uN.png" (vertical, 16x32)
        # and "main_pickaxe_l_rN.png" (horizontal, 32x16), six frames each:
        #   d_u1-3 = down, d_u4-6 = up;  l_r1-3 = left, l_r4-6 = right.
        # Same frame sizes and 3-frame timing as the axe set. If the files aren't
        # there (older asset folder) pickaxes quietly keep using the axe swing.
        # Files are named with "&" (main_pickaxe_d&u1.png); "_" is accepted too.
        def _pick_name(prefix, i):
            for sep in ("&", "_"):
                f = self.assets_dir / f"main_pickaxe_{prefix[0]}{sep}{prefix[2]}{i}.png"
                if f.exists():
                    return f
            return None

        def _pick(prefix, idxs):
            return [load_image(_pick_name(prefix, i)) for i in idxs]
        _pick_files = [_pick_name("d_u", i) for i in range(1, 7)] + \
                      [_pick_name("l_r", i) for i in range(1, 7)]
        if all(f is not None for f in _pick_files):
            self.pickaxe_attack_frames = {
                "down": _pick("d_u", (1, 2, 3)),
                "up": _pick("d_u", (4, 5, 6)),
                "left": _pick("l_r", (1, 2, 3)),
                "right": _pick("l_r", (4, 5, 6)),
            }
        else:
            self.pickaxe_attack_frames = {k: list(v) for k, v in self.axe_attack_frames.items()}

        # Empty-hand attack/place animations — "main_<dir>_handN.png".
        # Used when no weapon is held, AND for the placing animation
        # in sandbox mode (placing always uses the empty-hand motion,
        # even if a tool happens to be selected).
        self.empty_attack_frames = {
            "down": [
                load_image(self.assets_dir / "main_down_hand1.png"),
                load_image(self.assets_dir / "main_down_hand2.png"),
                load_image(self.assets_dir / "main_down_hand3.png"),
            ],
            "up": [
                load_image(self.assets_dir / "main_up_hand1.png"),
                load_image(self.assets_dir / "main_up_hand2.png"),
                load_image(self.assets_dir / "main_up_hand3.png"),
            ],
            "left": [
                load_image(self.assets_dir / "main_left_hand1.png"),
                load_image(self.assets_dir / "main_left_hand2.png"),
                load_image(self.assets_dir / "main_left_hand3.png"),
            ],
            "right": [
                load_image(self.assets_dir / "main_right_hand1.png"),
                load_image(self.assets_dir / "main_right_hand2.png"),
                load_image(self.assets_dir / "main_right_hand3.png"),
            ],
        }

        for k, imgs in self.frames.items():
            # Pixel-art friendly scaling: keep original proportions and scale by an integer factor.
            self.frames[k] = [
                pygame.transform.scale(i, (i.get_width() * self.scale, i.get_height() * self.scale)) for i in imgs
            ]

        # Wood / stone / gold variants of the sword, axe and pickaxe swings (see TOOL_TIER_PALETTES).
        self._tier_attack_frames = {}
        for _kind, _src in (("sword", self.attack_frames), ("axe", self.axe_attack_frames),
                            ("pickaxe", self.pickaxe_attack_frames)):
            # an old asset folder without the pickaxe frames reuses the axe swing -> axe rules
            _rk = "axe" if (_kind == "pickaxe" and self.pickaxe_attack_frames is not None
                            and _src["down"][0] is self.axe_attack_frames["down"][0]) else _kind
            for _tier in TOOL_TIER_PALETTES:
                _built = {}
                for d, lst in _src.items():
                    rules = _SWISH_RULES[_rk][d]
                    _built[d] = [
                        _tint_tool(i, _tier, rules[n], lst[rules[n][1]] if rules[n] and rules[n][0] == "match" else None,
                                   TOOL_TIER_GUARD.get(_tier) if _kind == "sword" else None)
                        for n, i in enumerate(lst)]
                self._tier_attack_frames[(_kind, _tier)] = _built

        for k, imgs in self.attack_frames.items():
            # Attack frames are wider than 16x16, so we must NOT force them into a square.
            self.attack_frames[k] = [
                pygame.transform.scale(i, (i.get_width() * self.scale, i.get_height() * self.scale)) for i in imgs
            ]

        for k, imgs in self.axe_attack_frames.items():
            self.axe_attack_frames[k] = [
                pygame.transform.scale(i, (i.get_width() * self.scale, i.get_height() * self.scale)) for i in imgs
            ]

        for k, imgs in self.pickaxe_attack_frames.items():
            self.pickaxe_attack_frames[k] = [
                pygame.transform.scale(i, (i.get_width() * self.scale, i.get_height() * self.scale)) for i in imgs
            ]

        for k, imgs in self.empty_attack_frames.items():
            self.empty_attack_frames[k] = [
                pygame.transform.scale(i, (i.get_width() * self.scale, i.get_height() * self.scale)) for i in imgs
            ]

        for _frames in self._tier_attack_frames.values():
            for k, imgs in _frames.items():
                _frames[k] = [
                    pygame.transform.scale(i, (i.get_width() * self.scale, i.get_height() * self.scale)) for i in imgs
                ]

        # Death animation: death/mainchar_death1..4.png (16x16, the body
        # topples to the right -- mirrored in _death_image when facing left).
        self.death_frames = load_frames(self.assets_dir / "death", "mainchar_death{}.png",
                                        range(1, 5), self.scale)

        # Bow poses: assets/player/bow/bow_<dir>1..5.png (up / down are 16x32, left / right 32x16:
        # the player's body plus the bow and the arrow being drawn).
        self.bow_frames = {
            d: load_frames(self.assets_dir / "bow", "bow_" + d + "{}.png", range(1, 6), self.scale)
            for d in ("up", "down", "left", "right")
        }
        # Walking with the bow: bowwalk_ready_<dir>1..3 = bow held, no arrow nocked;
        # bowwalk_loaded_<dir>1..3 = arrow nocked and pulled back. Same 3-frame walk cycle as
        # the normal walk frames (driven by _anim_i).
        self.bow_walk_frames = {
            kind: {
                d: load_frames(self.assets_dir / "bow", "bowwalk_" + kind + "_" + d + "{}.png",
                               range(1, 4), self.scale)
                for d in ("up", "down", "left", "right")
            }
            for kind in ("ready", "loaded")
        }

        # The player's own colours (Player Skin screen): applied last, to the finished frames.
        self._apply_skin_colors()

    # Every attribute of _load_sprites that holds player art.
    _SKIN_SPRITE_ATTRS = ("frames", "attack_frames", "axe_attack_frames", "pickaxe_attack_frames",
                          "empty_attack_frames", "_tier_attack_frames", "death_frames",
                          "bow_frames", "bow_walk_frames")

    def _apply_skin_colors(self) -> None:
        """Re-colour all the sprites with the saved skin (core/skin.py). Done AFTER the tool tiers
        are built, because those look for the original eye / sword-guard colours. Never lets a
        problem here break the game: the original colours are used instead."""
        try:
            skin.ensure_loaded(self.assets_dir.parent.parent / "saves" / "skin.json")
            mapping = skin.active_mapping()
            if not mapping:
                return
            for name in self._SKIN_SPRITE_ATTRS:
                if hasattr(self, name):
                    setattr(self, name, skin.map_surfaces(
                        getattr(self, name), lambda surf: skin.recolor(surf, mapping)))
        except Exception:
            pass

    def apply_skin(self) -> None:
        """Rebuild every sprite with the skin colours that are saved right now (live, in place)."""
        self._load_sprites()

    def _on_rescale(self, new_tile_size: int, new_scale: int, ratio: float) -> None:
        hb_w, hb_h = hitbox_size((0.45, 0.30), new_tile_size, new_scale)   # same physical size at every scale
        self.rect.width = hb_w
        self.rect.height = hb_h
        self.rect.x = int(self.pos.x)
        self.rect.y = int(self.pos.y)
        self.speed = 96 * max(1, new_scale)
        self._load_sprites()

    def rescale(self, new_tile_size: int, new_scale: int):
        """
        Live-apply a new display scale (1x-4x) to this SAME player object
        without recreating it (see create_player's docstring — a future
        multiplayer identity concern, so this must mutate in place).
        """
        super().rescale(new_tile_size, new_scale)

    def _active_attack_frames(self):
        """Return the attack frame dict matching the currently held weapon."""
        if self.held_kind in ("sword", "axe", "pickaxe") and self.held_tier in TOOL_TIER_PALETTES:
            return self._tier_attack_frames[(self.held_kind, self.held_tier)]
        if self.held_kind == "axe":
            return self.axe_attack_frames
        if self.held_kind == "pickaxe":
            return self.pickaxe_attack_frames
        if self.held_kind == "sword":
            return self.attack_frames
        return self.empty_attack_frames

    def current_image(self):
        if self.dying:
            return self._death_image()
        if self.attacking:
            return self._active_attack_frames()[self.attack_dir][self._attack_i]
        if self.casting:
            return self.empty_attack_frames[self.attack_dir][self._cast_i]
        if self.placing:
            return self.empty_attack_frames[self.attack_dir][self._place_i]
        hurt = hurt_anim.hurt_frame(self.death_frames, self.HURT_FRAMES, self._hurt_start_ms,
                                    self.HURT_ANIM_S)
        if hurt is not None and not self.sleeping:
            # the recoil art leans to the right; mirror it when facing left (like the death frames)
            return pygame.transform.flip(hurt, True, False) if self.direction == "left" else hurt
        if self._bow_pose_active():
            return self._bow_image()
        return self.frames[self.direction][self._anim_i]

    def _bow_pose_active(self) -> bool:
        """Is the bow pose what is drawn right now? (A swing, placing, a hit flinch, sleeping and
        dying all take priority over it.)"""
        if self.bow_dir is None or self.sleeping or self.dying or self.attacking or self.casting or self.placing:
            return False
        return hurt_anim.hurt_frame(self.death_frames, self.HURT_FRAMES, self._hurt_start_ms,
                                    self.HURT_ANIM_S) is None

    def _bow_image(self):
        """The bow sprite for the current state: while the player is really walking it is the
        bow WALK cycle -- 'ready' (bow held, no arrow) until the bow starts to be drawn, 'loaded'
        (arrow nocked) while it is drawn; standing still it is the idle / draw frame
        (bow_<dir>1..4), and the release frame (bow_<dir>5) always shows as it is."""
        d, f = self.bow_dir, max(0, min(4, self.bow_frame))
        if self.walking and f <= 3:
            kind = "loaded" if f >= 1 else "ready"
            frames = self.bow_walk_frames[kind][d]
            return frames[self._anim_i % len(frames)]
        return self.bow_frames[d][f]

    def is_alive(self):
        return self.hp > 0

    HIT_PARTICLES = "hit"           # particles.PARTICLE_COLORS key for what flies off when hit
    HURT_FRAMES = hurt_anim.HURT_FRAMES   # hit flinch = the first death frames, forward and back
    # The flinch lasts as long as the hit stun (you can swing again the instant it ends).
    HURT_ANIM_S = combat.flinch_for_stun(combat.HIT_STUN_PLAYER_S, combat.HURT_RECOVERY_PLAYER_S)

    def take_damage(self, amount: int, attacker=None):
        """Apply a hit. Refused only when already dead or inside the explicit respawn
        protection -- there is no "just got hit" immunity, so how often something can
        hurt the player is decided by the attacker (cooldowns, one hit per swing, timers).
        `attacker` is who did it (a mob, lava's ENV, None) -- unused for now, but every
        caller passes it so per-attacker rules can live here later (multiplayer)."""
        if self._protect_t > 0 or self.hp <= 0:
            return False
        self.hp = max(0, self.hp - amount)
        if len(self.hit_fx) < 6:
            self.hit_fx.append((amount, attacker))
        # Flinch (the first death frames, forward and back) -- but not over a swing / placing
        # animation or a bed pose, and a killing blow goes straight to the death animation.
        self._hurt_start_ms = hurt_anim.start(
            busy=self.hp <= 0 or self.attacking or self.casting or self.placing or self.sleeping)
        return True

    def hit_stun(self, seconds: float = combat.HIT_STUN_PLAYER_S) -> None:
        """A mob's blow landed: for `seconds` (counted from the hit) we can't start a swing --
        the player-side twin of the "paralysis" a mob gets when we hit it. Walking still works."""
        self.stun_t = max(self.stun_t, seconds)

    # ── Death animation ────────────────────────────────────────────────
    # Sequence: the death frames play one after another, then the last one
    # fades out (alpha). game_panel calls start_death() the moment HP hits 0,
    # ticks update_death() every frame while the game-over state is active,
    # and only shows the "You died" screen once death_anim_finished is True.

    def start_death(self) -> None:
        """Begin the death animation. Safe to call every frame (no-op once started)."""
        if self.dying:
            return
        self.dying = True
        self._death_t = 0.0
        self.attacking = False
        self.casting = False
        self.placing = False
        self.stun_t = 0.0
        self._knock_t = 0.0
        self._knock_vel.update(0, 0)

    def update_death(self, dt: float) -> None:
        if self.dying:
            self._death_t += dt

    def reset_death(self) -> None:
        """Back to normal (called on respawn)."""
        self.dying = False
        self._death_t = 0.0

    @property
    def death_anim_finished(self) -> bool:
        """True when there is no death animation still playing -- either the
        player isn't dying at all, or the frames and the fade have both finished."""
        if not self.dying:
            return True
        return self._death_t >= len(self.death_frames) * self.death_frame_time + self.death_fade_time

    def _death_frame_index(self) -> int:
        return min(len(self.death_frames) - 1, int(self._death_t / self.death_frame_time))

    def _death_fade(self) -> float:
        """0.0 while the death frames play, then 0 -> 1 over death_fade_time."""
        t = self._death_t - len(self.death_frames) * self.death_frame_time
        if t <= 0.0:
            return 0.0
        if self.death_fade_time <= 0.0:
            return 1.0
        return min(1.0, t / self.death_fade_time)

    def _death_image(self):
        img = self.death_frames[self._death_frame_index()]
        # The death art topples to the right; mirror it when facing left.
        if self.direction == "left":
            return pygame.transform.flip(img, True, False)
        return img

    # Set every frame by GamePanel while the Invisibility potion is active.
    invisible: bool = False

    def shadow_alpha(self, base: int = 50, viewer_is_self: bool = True) -> int:
        """Ground-shadow opacity: constant, except it fades out together with
        the sprite during the death fade. While invisible: barely there for the
        player themself, and none at all for anyone else. None while lying in a bed: the
        sleeping pose is not standing on the ground, so there is nothing to cast a shadow."""
        if self.sleeping and not self.dying:
            return 0
        if self.invisible and not self.dying:
            return max(6, base // 6) if viewer_is_self else 0
        if not self.dying:
            return base
        return max(0, int(base * (1.0 - self._death_fade())))

    def get_draw_image(self, viewer_is_self: bool = True):
        """The sprite to draw this frame, as seen by a given viewer.

        While invisible: the player themself sees a faint, shimmering ghost (so
        they can find themselves); EVERYONE ELSE sees nothing (None) -- the
        sprite is not drawn at all, like Minecraft. Only the rare aura mote is
        left to give them away. Single-player always passes the default
        (viewer_is_self=True); a future multiplayer renderer calls this with
        viewer_is_self=(player is the local player) for each player it draws.
        """
        img = self._base_draw_image()
        if img is None or not self.invisible or self.dying:
            return img
        if not viewer_is_self:
            return None
        shimmer = 0.5 + 0.5 * math.sin(pygame.time.get_ticks() / 260.0)
        ghost = img.copy()
        ghost.set_alpha(min(img.get_alpha() if img.get_alpha() is not None else 255,
                            34 + int(26 * shimmer)))
        return ghost

    def _base_draw_image(self):
        img = self.current_image()
        if self.dying:
            # No hit-flicker while dying; after the death frames the sprite
            # fades out (the same alpha fade the monsters use).
            fade = self._death_fade()
            if fade <= 0.0:
                return img
            img = img.copy()
            img.set_alpha(max(0, int(255 * (1.0 - fade))))
            return img
        if self._protect_t <= 0:
            return img                  # being hit never changes the sprite (see hit_fx particles)

        # Retro flicker while the explicit RESPAWN PROTECTION lasts: alternate visibility/alpha.
        if int(self._protect_t * 20) % 2 == 0:
            return None
        temp = img.copy()
        temp.set_alpha(140)
        return temp

    def get_draw_pos(self):
        # Convert hitbox position to sprite position.
        # Important: some attack frames are wider (ex: 32x16) than the walk frames (16x16).
        # If we simply center the wider image, the character looks like they "step" sideways.
        # To avoid that, we anchor attack frames so the *body* stays where the normal sprite is.
        img = self.current_image()

        # Use the normal (walk) frame width as the "body width" reference.
        # Placing reuses empty-hand frames, which are 16x16 like the walk
        # frames, so it never hits the width-mismatch branch below — but it
        # still needs a direction to anchor against, so treat it like attacking.
        bow_pose = self._bow_pose_active()
        anchored = self.attacking or self.casting or self.placing or bow_pose
        pose_dir = self.bow_dir if bow_pose else self.attack_dir
        base_dir = pose_dir if anchored else self.direction
        normal_w = self.frames[base_dir][0].get_width()
        normal_h = self.frames[base_dir][0].get_height()

        # Normal sprite position (body anchored): centered on hitbox.
        normal_x = self.rect.centerx - normal_w // 2

        if anchored and img.get_width() != normal_w:
            # Right-attack sprites extend to the right: keep their left edge fixed.
            if pose_dir == "right":
                x = normal_x
            # Left-attack sprites extend to the left: keep their right edge fixed.
            elif pose_dir == "left":
                x = normal_x + normal_w - img.get_width()
            else:
                x = self.rect.centerx - img.get_width() // 2
        else:
            x = self.rect.centerx - img.get_width() // 2

        # For Y, we normally align feet by matching the bottom.
        # But if an attack frame is taller (ex: extra pixels below the feet on down-attack),
        # aligning to the attack bottom can make the body appear to "step".
        # So for down-attacks with different height, anchor using the normal (walk) height.
        if anchored and pose_dir == "down" and img.get_height() != normal_h:
            y = self.rect.bottom - normal_h
        else:
            y = self.rect.bottom - img.get_height()

        if self.sleeping and not self.dying:
            # The down0 sprite is a standing-height pose being reused
            # for "lying in bed" (see the sleeping flag's own comment
            # above __init__) — normal feet-at-rect.bottom anchoring
            # puts the head noticeably higher than where the bed art's
            # own pillow sits. This is a plain pixel offset, not
            # anything geometric derived from the bed tile — nudge
            # SLEEP_DRAW_Y_OFFSET_RATIO up/down (as a fraction of
            # tile_size) if it needs further adjustment once actually
            # seen in-game; there's no way to compute the "correct"
            # value without eyes on the real rendering.
            y += int(self.tile_size * self.SLEEP_DRAW_Y_OFFSET_RATIO)

        return x, y

    def _tick_energy(self, dt: float) -> None:
        """Refill energy once the post-swing delay is over (never mid-swing)."""
        if self.energy_denied_t > 0:
            self.energy_denied_t = max(0.0, self.energy_denied_t - dt)
        drain = 0.0
        if self._sprinting:                      # sprinting: more in water than on land
            drain = (self.ENERGY_SWIM_SPRINT_DRAIN_PER_S if self._swim_moving
                     else self.ENERGY_SPRINT_DRAIN_PER_S)
        elif self._swim_moving:                  # just paddling
            drain = self.ENERGY_SWIM_DRAIN_PER_S
        if drain > 0.0:
            # Effort: energy drains, nothing refills, and the post-effort delay restarts
            # (so regen only resumes a moment after you stop sprinting / paddling).
            self.energy = max(0.0, self.energy - drain * dt)
            self._energy_delay_t = self.ENERGY_REGEN_DELAY_S
            if self.energy < self.ENERGY_ATTACK_COST:
                self._energy_exhausted = True
        elif self._energy_delay_t > 0:
            self._energy_delay_t = max(0.0, self._energy_delay_t - dt)
        elif self.energy < self.max_energy and not self.attacking:
            self.energy = min(float(self.max_energy), self.energy + self.ENERGY_REGEN_PER_S * dt)
        if self._energy_exhausted and self.energy >= self.ENERGY_RESUME_AT:
            self._energy_exhausted = False
        self._swim_moving = False        # valid for one tick; update() raises them again each frame
        self._sprinting = False

    def place_energy_cost(self, item_name: str) -> float:
        """Energy one placement of `item_name` costs (walls cost double)."""
        mult = self.ENERGY_PLACE_WALL_MULT if item_name in self.PLACE_WALL_ITEMS else 1.0
        return self.ENERGY_PLACE_COST * mult

    def can_afford_energy(self, cost: float) -> bool:
        """Enough energy for an action of `cost`? Flashes the HUD bar when not."""
        if self._energy_exhausted or self.energy < cost:
            self.energy_denied_t = 0.35
            return False
        return True

    def spend_energy(self, cost: float) -> None:
        """Pay `cost` energy (same bookkeeping as a swing: regen delay, exhaustion)."""
        self.energy = max(0.0, self.energy - cost)
        self._energy_delay_t = self.ENERGY_REGEN_DELAY_S
        if self.energy < self.ENERGY_ATTACK_COST:
            self._energy_exhausted = True
        self._overexert_hunger()

    def _overexert_hunger(self) -> None:
        """The action that just left you exhausted (too little energy for another one --
        the same point where the HUD shows 0) burns extra hunger."""
        if self.energy < self.ENERGY_ATTACK_COST:
            self.hunger = max(0, self.hunger - self.HUNGER_EXHAUSTED_ACTION_COST)

    def restore_energy(self) -> None:
        self.energy = float(self.max_energy)
        self._energy_exhausted = False
        self._energy_delay_t = 0.0
        self.energy_denied_t = 0.0

    def start_attack(self):
        # Start an attack if we're not already attacking and the cooldown is finished.
        if self.attacking or self.casting or self._attack_cd_t > 0 or self.stun_t > 0:
            return False
        # No energy, no swing (the HUD bar flashes so the player sees why).
        cost = self.ENERGY_ATTACK_COST * (self.ENERGY_SWIM_ATTACK_MULT if self.swimming else 1.0)
        if self._energy_exhausted or self.energy < cost:
            self.energy_denied_t = 0.35
            return False
        self.energy = max(0.0, self.energy - cost)
        self._energy_delay_t = self.ENERGY_REGEN_DELAY_S
        if self.energy < self.ENERGY_ATTACK_COST:
            self._energy_exhausted = True
        self._overexert_hunger()
        self.attacking = True
        self.attack_weapon = self.weapon_kind
        self.attack_angle = (self.aim_angle if self.aim_angle is not None
                             else combat.facing_angle(self.direction))
        self.attack_dir = combat.facing_from_angle(self.attack_angle)
        self.direction = self.attack_dir
        self._attack_t = 0.0
        self._attack_i = 0
        self.attack_damage_applied = False
        return True

    def can_cast(self) -> bool:
        """A spell needs a free hand: not mid-swing, mid-cast, placing or stunned."""
        return not (self.attacking or self.casting or self.placing or self.stun_t > 0)

    def start_cast(self, angle: float) -> None:
        """Play the empty-hand swing toward `angle`. No hitbox, no lunge."""
        self.casting = True
        self.attack_dir = self.direction = combat.facing_from_angle(angle)
        self._cast_t = 0.0
        self._cast_i = 0

    def start_placing(self):
        """
        Start the short empty-hand placing animation (RMB, sandbox mode).
        Independent of the attack/cooldown state — placing a block doesn't
        use a weapon swing, so it shouldn't be blocked by the attack
        cooldown, and it shouldn't trigger weapon damage logic either.
        """
        if self.attacking or self.casting or self.placing:
            return False
        self.placing = True
        self.attack_dir = self.direction  # reuse the same anchor field for sizing
        self._place_t = 0.0
        self._place_i = 0
        return True

    def _tick_lunge(self, dt: float, colliders_for_rect, entity_rects=()) -> None:
        """A swing steps the player forward along the swing angle (the arena fighters' attack
        move): PLAYER_LUNGE_TILES spread over the wind-up + strike frames, stopped by walls and
        bodies like any other move. Not while swimming."""
        # Shovels and pickaxes are for digging, not lunging: the swing stays planted so lining up a dig
        # (or filling a hole next to you) can't shove you off the tile you're aiming at.
        if self.swimming or self.attack_weapon in ("shovel", "pickaxe"):
            return
        span = self.attack_frame_time * 2
        inside = min(self._attack_t, span) - max(self._attack_t - dt, 0.0)
        if inside <= 0.0:
            return
        dist = tile_px(combat.PLAYER_LUNGE_TILES, self.tile_size, self.scale) * inside / span
        # The swing's step forward shrinks with whatever is slowing us (cobweb, lava): without this,
        # attacking inside a web would hop you straight out of it.
        dist *= min(1.0, self.swim_mult)
        self.sweep_move(combat.unit(self.attack_angle) * dist, colliders_for_rect, entity_rects)

    def attack_hitbox_active(self):
        # Make the hitbox active during the middle of the animation.
        # (This feels more natural than dealing damage instantly on key press.)
        return self.attacking and self._attack_t >= self.attack_frame_time and self._attack_t <= (self.attack_frame_time * 2)

    @property
    def aim_origin(self) -> pygame.Vector2:
        """Where the aim arrow is centred and where a swing starts: the torso, a little above the
        feet box the player stands on (whole art pixels, so it is the same spot at every scale)."""
        return pygame.Vector2(self.rect.centerx,
                              self.rect.bottom - tile_px(0.35, self.tile_size, self.scale))

    def current_aim_angle(self) -> float:
        """The angle the player is aiming along right now (radians, screen space)."""
        if self.aim_angle is not None:
            return self.aim_angle
        return combat.facing_angle(self.direction)

    def attack_sector(self):
        """(origin, angle, reach_px, arc_radians) of the swing in progress -- or of the swing that
        WOULD start now when not attacking. A cone, not a box: it strikes in any direction."""
        angle = self.attack_angle if self.attacking else self.current_aim_angle()
        reach_tiles, arc_degrees = combat.weapon_hitbox(
            self.attack_weapon if self.attacking else self.weapon_kind)
        reach = tile_px(reach_tiles, self.tile_size, self.scale)
        return (self.aim_origin, angle, reach, math.radians(arc_degrees))

    def attack_hits_rect(self, rect: pygame.Rect) -> bool:
        """Does the current swing's cone reach `rect` (a monster's or animal's hurt box)?"""
        origin, angle, reach, arc = self.attack_sector()
        return combat.sector_hits_rect(origin, angle, reach, arc, rect)

    def ready_to_attack(self) -> bool:
        """Could a swing start right now? (The aim arrow turns red when not.)"""
        if self.attacking or self.casting or self._attack_cd_t > 0 or self.stun_t > 0 or self._energy_exhausted:
            return False
        cost = self.ENERGY_ATTACK_COST * (self.ENERGY_SWIM_ATTACK_MULT if self.swimming else 1.0)
        return self.energy >= cost

    def attack_progress(self) -> float:
        """0 -> 1 across the three swing frames (0 when not attacking)."""
        if not self.attacking:
            return 0.0
        return max(0.0, min(1.0, self._attack_t / (self.attack_frame_time * 3)))

    def handle_input(self, input_manager=None):
        """
        Return (Vector2(dx,dy), running).
        If input_manager is provided, use it (supports mouse + rebindable keys).
        Falls back to hardcoded WASD if not.
        """
        if getattr(self, "riding", False):
            return pygame.Vector2(0, 0), False     # carried by a minecart: no walking (the cart moves us)
        if getattr(self, "input_blocked", False):
            # A screen (inventory, chest, trade...) is open: the world keeps running like in
            # Minecraft, but the player stands still -- no walking or sprinting. Timers, hunger,
            # knockback and respawn protection all keep ticking in update().
            return pygame.Vector2(0, 0), False
        if input_manager is not None:
            dx, dy, run = input_manager.movement()
            return pygame.Vector2(dx, dy), run

        # Legacy fallback (used when no InputManager is available)
        keys = pygame.key.get_pressed()
        dx = 0
        dy = 0
        if keys[pygame.K_a] or keys[pygame.K_LEFT]:  dx -= 1
        if keys[pygame.K_d] or keys[pygame.K_RIGHT]: dx += 1
        if keys[pygame.K_w] or keys[pygame.K_UP]:    dy -= 1
        if keys[pygame.K_s] or keys[pygame.K_DOWN]:  dy += 1
        run = keys[pygame.K_LSHIFT] or keys[pygame.K_RSHIFT]
        return pygame.Vector2(dx, dy), run

    def _tick_hunger(self, dt: float, moving: bool, running: bool, allow_regen: bool = True):
        """
        Drains while moving (faster while sprinting, nothing while
        standing still — matching real Minecraft's rule that pure
        idling costs no hunger), fuels slow HP regen once well-fed, and
        causes periodic damage once starving.

        allow_regen=False suppresses just the passive-regen branch —
        used while resting in a bed (see the sleeping branch in
        update() below), where _tick_bed_rest_heal takes over healing
        at its own faster rate across the full hunger>0 range instead
        of only once hunger's already >= HUNGER_REGEN_THRESHOLD.
        Without this, both mechanisms could fire in the same window
        whenever hunger happens to already be high, healing faster
        than either was tuned for on its own. Drain and starvation are
        unaffected either way — resting doesn't grant immunity from
        starving if you rest right through 0 hunger.

        Starvation damage goes through take_damage (so respawn protection
        blocks it like any other hit), and is
        floored at 1 HP rather than able to kill — matching Minecraft's
        Normal-difficulty behaviour rather than Hard's. There's no
        difficulty setting in this game to key off of, so that's the
        safer default: hunger becomes a real, felt pressure without an
        unannounced "you starved to death".
        """
        if moving and self.hunger > 0:
            self._hunger_drain_t += dt
            interval = self.HUNGER_DRAIN_RUN_INTERVAL_S if running else self.HUNGER_DRAIN_WALK_INTERVAL_S
            if self._hunger_drain_t >= interval:
                self._hunger_drain_t -= interval
                self.hunger = max(0, self.hunger - 1)

        if allow_regen and self.hunger >= self.HUNGER_REGEN_THRESHOLD and self.hp < self.max_hp:
            self._hunger_regen_t += dt
            if self._hunger_regen_t >= self.HUNGER_REGEN_INTERVAL_S:
                self._hunger_regen_t = 0.0
                self.hp = min(self.max_hp, self.hp + 1)
                self.hunger = max(0, self.hunger - 1)
        else:
            self._hunger_regen_t = 0.0

        if self.hunger <= 0:
            self._starve_t += dt
            if self._starve_t >= self.STARVE_DAMAGE_INTERVAL_S:
                self._starve_t = 0.0
                if self.hp > 1:
                    if self.take_damage(1):
                        self._just_starved = True
        else:
            self._starve_t = 0.0

        # Last-gasp countdown: no hunger AND on 1 HP -> you die when it runs out.
        if self.hunger <= 0 and 0 < self.hp <= 1:
            self._starve_death_t = max(0.0, self._starve_death_t - dt)
            if self._starve_death_t <= 0.0:
                if self.take_damage(self.hp):          # (refused during respawn protection:
                    self._just_starved = True          #  it simply tries again next frame)
        else:
            self._starve_death_t = self.STARVE_DEATH_COUNTDOWN_S

    @property
    def starve_countdown(self):
        """Seconds left before starving to death, or None when not in that state."""
        if self.hunger <= 0 and 0 < self.hp <= 1:
            return self._starve_death_t
        return None

    def _tick_bed_rest_heal(self, dt: float):
        """
        Accelerated HP recovery while resting in a bed (see
        game_panel._enter_sleep and the sleeping branch in update()
        below) — distinct from _tick_hunger's passive regen, which
        only kicks in once hunger's already >= HUNGER_REGEN_THRESHOLD.
        This is the deliberate "rest to recover" trade: spend hunger
        you already have, ANY amount above 0, to heal faster than
        passively waiting would — not just when you're already
        well-fed. Works day or night; it's the same physical state
        either way. Stops the instant hunger hits 0 (no more healing —
        _tick_hunger's own starvation branch, called alongside this
        one, is what still applies from there) or HP is already full.
        """
        if self.hunger <= 0 or self.hp >= self.max_hp:
            self._bed_rest_heal_t = 0.0
            return
        self._bed_rest_heal_t += dt
        if self._bed_rest_heal_t >= self.BED_REST_HEAL_INTERVAL_S:
            self._bed_rest_heal_t = 0.0
            self.hp = min(self.max_hp, self.hp + 1)
            self.hunger = max(0, self.hunger - 1)

    def eat(self, hunger_restore: int) -> bool:
        """Restore hunger points (2 per icon, same scale as HP/hearts).
        Returns False and restores nothing if already at max hunger —
        same 'can't overheal' guard potion-drinking already uses for
        HP, see game_panel._eat_food / _use_held_item."""
        if self.hunger >= self.max_hunger:
            return False
        self.hunger = min(self.max_hunger, self.hunger + hunger_restore)
        return True

    # While shoving something out of the way the player only gets this fraction
    # of its normal speed, and the thing shoved moves at that same speed.
    PUSH_SPEED_RATIO = 0.55

    def update(self, dt: float, colliders_for_rect, entity_rects=(), push_fn=None):
        # `dt` is seconds since last frame (makes movement frame-rate independent).
        # `colliders_for_rect(rect)` returns a list of solid tile rects near the player.
        # `entity_rects` is an optional list of OTHER entities' rects
        # (monsters, sheep — see game_panel's call site) that should
        # also physically block the player, same as a wall would. Both
        # lists get checked together below rather than as a separate
        # pass — the resolution logic (push the player back out along
        # whichever axis it moved into the rect on) is identical either
        # way, a solid tile and a solid monster are just two different
        # SOURCES of the same kind of rect.
        if self.dying:
            return   # death animation is driven by update_death(), not by controls
        self.walking = False        # set again below if we really move this frame
        self._tick_energy(dt)
        if self._protect_t > 0:
            self._protect_t = max(0.0, self._protect_t - dt)
        if self.stun_t > 0:
            self.stun_t = max(0.0, self.stun_t - dt)

        if self._attack_cd_t > 0:
            self._attack_cd_t = max(0.0, self._attack_cd_t - dt)

        if self.sleeping:
            # Locked down-facing, idle frame, in place — see the
            # sleeping flag's own comment above __init__. Re-asserted
            # every frame (not just set once on entry) so nothing else
            # can drift it. allow_regen=False hands healing over to
            # _tick_bed_rest_heal instead (see its own docstring for
            # why) — hunger drain (irrelevant, not moving) and
            # starvation still work normally through _tick_hunger.
            self.direction = "down"
            self._anim_i = 0
            self._tick_hunger(dt, moving=False, running=False, allow_regen=False)
            self._tick_bed_rest_heal(dt)
            return

        # Knockback — overrides all other movement briefly
        if self._knock_t > 0:
            self._knock_t = max(0.0, self._knock_t - dt)
            # Stops at solid tiles/objects and solid entities (see LivingEntity.knockback_move).
            self.knockback_move(self._knock_vel * dt, colliders_for_rect, entity_rects)
            self._tick_hunger(dt, moving=False, running=False)
            return

        # Attack state: we lock movement, only play the attack animation.
        if self.attacking:
            self._attack_t += dt
            self._attack_i = min(2, int(self._attack_t // self.attack_frame_time))
            self._tick_lunge(dt, colliders_for_rect, entity_rects)
            if self._attack_t >= (self.attack_frame_time * 3):
                self.attacking = False
                self._attack_cd_t = self.attack_cooldown
            self._tick_hunger(dt, moving=False, running=False)
            return

        # Casting state: stand still for the three empty-hand frames.
        if self.casting:
            self._cast_t += dt
            self._cast_i = min(2, int(self._cast_t // self.attack_frame_time))
            if self._cast_t >= (self.attack_frame_time * 3):
                self.casting = False
            self._tick_hunger(dt, moving=False, running=False)
            return

        # Placing state: same idea as attacking, but no cooldown and no
        # damage hitbox — purely a short visual cue that something was placed.
        if self.placing:
            self._place_t += dt
            self._place_i = min(2, int(self._place_t // self.place_anim_time))
            if self._place_t >= (self.place_anim_time * 3):
                self.placing = False
            self._tick_hunger(dt, moving=False, running=False)
            return

        move, run = self.handle_input(getattr(self, '_input_manager', None))
        if run and self.hunger <= self.SPRINT_MIN_HUNGER:
            run = False
        moving = move.length_squared() > 0
        if run and (self._energy_exhausted or self.energy <= 0.0):
            run = False                                     # no energy: walk, don't sprint
            if moving:
                self.energy_denied_t = max(self.energy_denied_t, 0.2)
        if moving and self.swimming and (self._energy_exhausted or self.energy <= 0.0):
            # Too tired to paddle: no energy, no swimming.  Only the current still carries
            # you.  Standing still refills energy, so you can paddle again in a moment.
            moving = False
            move = pygame.Vector2(0, 0)
            self.energy_denied_t = max(self.energy_denied_t, 0.2)    # the energy bar flashes
        self._tick_hunger(dt, moving, run)
        self._swim_moving = moving and self.swimming      # paddling costs energy (_tick_energy)
        self._sprinting = moving and run                  # so does sprinting
        if moving:
            # Pick which direction animation to show.
            if move.x < 0:
                self.direction = "left"
            elif move.x > 0:
                self.direction = "right"
            elif move.y < 0:
                self.direction = "up"
            elif move.y > 0:
                self.direction = "down"

        if moving:
            move = move.normalize()
            speed = (self.speed * getattr(self, "speed_mult", 1.0) * (1.5 if run else 1.0)
                     * self.swim_mult           # slower while swimming (swim.py)
                     * self.bow_move_mult)      # ... and while a bow is drawn

            delta = move * speed * dt

            # One shared collision routine (LivingEntity.sweep_move): walls/objects block,
            # standing mobs get pushed aside via push_fn (see game_panel.
            # _push_entity_by_rect) or block if they can't move, and a body that is
            # already overlapping us never snaps us through it into a wall.
            p0 = pygame.Vector2(self.pos)
            self.sweep_move(delta, colliders_for_rect, entity_rects,
                            push_fn=push_fn, push_ratio=self.PUSH_SPEED_RATIO)
            self._record_step(p0, delta)

            # Advance animation — faster when sprinting to match movement speed. Only while we really
            # moved: pushing against a wall / tree / mob shows the standing frame, not a walk on the spot.
            if self.step_ratio < self.BLOCKED_STEP_RATIO:
                self._anim_t = 0.0
                self._anim_i = 0
            else:
                self.walking = True
                frame_interval = 0.12 / (1.5 if run else 1.0) / self.swim_mult   # slower strokes in water
                self._anim_t += dt
                if self._anim_t >= frame_interval:
                    self._anim_t %= frame_interval  # keep remainder so no time is lost between frames
                    self._anim_i = (self._anim_i + 1) % len(self.frames[self.direction])
        else:
            # When idle, always show the first frame.
            self._anim_t = 0.0
            self._anim_i = 0