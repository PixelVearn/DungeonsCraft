"""
villager_elf.py
---------------
VillagerElf: the ELF flavour of Villager (villager.py) -- only what is specific to elves:

* its art: the elf NPC sprites (assets/npc/elf/) with the purple cloak palette-swapped per
  profession; babies keep the original colours, just smaller;
* its combat numbers: a guard fights with a dagger (short reach, 3 damage) and its iron armour only
  stops monsters, not the player.

Everything else (routine, beds, panic, guards, bell, trading ...) is in Villager, and the grudge AI in
grudge.py.  VillagerHuman (villager_human.py) is a sibling, not a subclass: a human is no kind of elf.
"""
from __future__ import annotations

import pygame

from dungeonscraft.entities.villager import CHILD_SCALE, Villager

# ── Profession colours (palette swap of the elf's purple cloak) ─────────
# Source cloak colours in npc/elf/*.png -> role in a palette.
_ELF_CLOAK = {
    (69, 40, 60): "main", (99, 57, 92): "light", (48, 28, 36): "dark",
    (82, 54, 93): "mid", (86, 50, 80): "mid",
}
PALETTES: dict[str, dict[str, tuple[int, int, int]]] = {
    "farmer":     {"main": (150, 118, 48), "light": (196, 160, 72), "dark": (86, 64, 28),  "mid": (122, 94, 40)},
    "smith":      {"main": (84, 90, 104),  "light": (126, 134, 150), "dark": (44, 48, 58),  "mid": (104, 112, 126)},
    "builder":    {"main": (160, 92, 42),  "light": (204, 128, 64),  "dark": (90, 48, 22),  "mid": (180, 108, 52)},
    "alchemist":  {"main": (56, 88, 164),  "light": (92, 128, 208),  "dark": (30, 46, 98),  "mid": (72, 108, 186)},
    "prospector": {"main": (150, 56, 46),  "light": (198, 86, 66),   "dark": (86, 30, 26),  "mid": (174, 70, 56)},
    "librarian":  {"main": (140, 48, 104), "light": (186, 84, 144),  "dark": (80, 24, 62),  "mid": (162, 64, 122)},
    # Guards wear iron armour: a bright polished-steel cloak (the smith's is a darker slate).
    # NOTE: only used when GUARD_USES_ORIGINAL_SKIN (below) is False.
    "guard":      {"main": (138, 150, 170), "light": (196, 206, 222), "dark": (78, 86, 102),  "mid": (166, 178, 196)},
    "commoner":   {"main": (176, 156, 128), "light": (216, 198, 166), "dark": (108, 92, 72), "mid": (196, 176, 146)},
    # (no "child" entry on purpose: babies keep the elf's ORIGINAL sprite colours, just smaller)
}
# Guards keep the elf's ORIGINAL art (the purple cloak from npc/elf/*.png), like the
# babies do, instead of the steel-grey recolour in PALETTES["guard"]. Set this to False to
# bring the steel-grey guard look back.
GUARD_USES_ORIGINAL_SKIN = True
_FRAME_CACHE: dict[tuple[str, int], tuple[dict, dict, list]] = {}


def _shrink(surf: pygame.Surface) -> pygame.Surface:
    w, h = surf.get_size()
    return pygame.transform.scale(surf, (max(1, int(w * CHILD_SCALE)), max(1, int(h * CHILD_SCALE))))


def _recolor(surf: pygame.Surface, mapping: dict) -> pygame.Surface:
    out = surf.copy()
    px = pygame.PixelArray(out)
    for src, dst in mapping.items():
        px.replace(src, dst)
    px.close()
    return out


class VillagerElf(Villager):
    SPRITE_NAME = "elf"            # npc/elf/move/elf1-12.png, attack/elf_att_*.png, death/elf_death1-4.png

    # A guard fights with a dagger: quick short jabs (see Villager for the timings).
    ATTACK_REACH_TILES = 1.0       # a full tile from the body centre, no further, the same in every direction
    ATTACK_ARC_DEGREES = 60.0
    GUARD_DAMAGE = 3               # a dagger jab: one hit kills a slime (3 HP), two kill an undead (5 HP)
    GUARD_ARMOR_VS_PLAYER = False  # elf guards: the armour only stops monsters (human guards: everybody)

    # ── Sprites: palette-swapped cloak per profession ───────────────────

    def _load_sprites(self) -> None:
        super()._load_sprites()
        # Keep the untouched (purple) frames: every palette swap must start from
        # THESE, never from frames that were already recoloured for another role.
        self._pristine = (self.frames, self.attack_frames, self.death_frames)
        self._apply_palette()

    def _apply_palette(self) -> None:
        pal = PALETTES.get(self.profession)
        if self.profession == "guard" and GUARD_USES_ORIGINAL_SKIN:
            pal = None                              # guards show the original elf art
        if not pal and self.profession != "child":
            # No palette: show the ORIGINAL art. Must be set explicitly, not just
            # skipped: the profession is assigned after construction, so the frames may
            # still be another role's recolour (e.g. the commoner's) from before.
            self.frames, self.attack_frames, self.death_frames = self._pristine
            self._base_size = self.frames["down"][0].get_size()
            return
        key = (self.profession, self.scale)
        cached = _FRAME_CACHE.get(key)
        if cached is None:
            mapping = {src: pal[role] for src, role in _ELF_CLOAK.items()} if pal else {}   # child: no swap
            src_frames, src_attack, src_death = self._pristine
            frames = {d: [_recolor(s, mapping) for s in lst] for d, lst in src_frames.items()}
            attack = {d: [_recolor(s, mapping) for s in lst] for d, lst in src_attack.items()}
            death = [_recolor(s, mapping) for s in src_death]
            if self.profession == "child":          # original colours, just smaller
                frames = {d: [_shrink(s) for s in lst] for d, lst in frames.items()}
                attack = {d: [_shrink(s) for s in lst] for d, lst in attack.items()}
                death = [_shrink(s) for s in death]
            cached = (frames, attack, death)
            _FRAME_CACHE[key] = cached
        self.frames, self.attack_frames, self.death_frames = cached
        # Sprites are positioned (and the hp bar / badges anchored) from the walk-frame size.
        self._base_size = self.frames["down"][0].get_size()