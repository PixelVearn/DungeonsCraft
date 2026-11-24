"""
skin.py
-------
Player skin colours (Settings of the look of the hero, edited in the Player Skin screen).

The hero art has only a handful of exact colours, and EVERY animation (walking, swinging an axe,
bow poses, death ...) is drawn with those same colours. So a skin is simply a table
"original colour -> my colour": the editor changes the table, and the player's frames are
re-coloured with it once, when they are (re)loaded (Player._apply_skin_colors). The art files on
disk are never touched, so the shading and the little texture of the cape stay exactly as drawn.

What can be changed (PARTS below): cape / hood (4 shades), skin, hair, eyes, tunic (2 shades),
pants, boots. The black outline and every tool / bow colour are left alone. The white of the eye is
white like the iron tools, so the loader first marks the white pixels that touch a pupil with a
private colour (EYE_MARK) and only those are re-coloured (see load_image).

The skin you are wearing is saved to <project>/saves/skin.json. Your named skins ("My Skins" in the
editor) are kept separately in <project>/saves/skin_library.json, so you can save a look, load it
later and keep changing it.
"""
from __future__ import annotations

import json
import random
from pathlib import Path

import pygame

# (part id, label, ORIGINAL colour of each shade as drawn in the art, name of each shade)
# The FIRST shade of a part is its main colour; the other shades are lighter / darker versions.
PARTS = (
    ("cape",  "Cape / Hood", ((161, 153, 153), (150, 138, 138), (127, 122, 122), (116, 112, 112)),
     ("Main", "Mid", "Dark", "Trim")),
    ("skin",  "Skin",  ((213, 164, 164),), ("Skin",)),
    ("hair",  "Hair",  ((99, 16, 8),),     ("Hair",)),
    ("eyes",  "Eyes",  ((6, 118, 204),),   ("Eyes",)),
    ("eyewhite", "Eye White", ((255, 255, 255),), ("Eyeball",)),
    ("tunic", "Tunic", ((15, 35, 6), (19, 47, 6)), ("Main", "Light")),
    ("pants", "Pants", ((34, 28, 27),),    ("Pants",)),
    ("boots", "Boots", ((68, 20, 3),),     ("Boots",)),
)
PART_IDS = tuple(p[0] for p in PARTS)

# Private colour that the loader gives to the eye-white pixels (never used by any art file).
EYE_MARK = (254, 253, 252)
_PUPIL = (6, 118, 204)
_WHITE = (255, 255, 255)
_PART = {p[0]: p for p in PARTS}


# ── colour helpers ─────────────────────────────────────────────────────────────

def _clamp(v) -> int:
    return max(0, min(255, int(round(v))))


def _rgb(c) -> tuple:
    return (_clamp(c[0]), _clamp(c[1]), _clamp(c[2]))


def _lum(c) -> float:
    return 0.299 * c[0] + 0.587 * c[1] + 0.114 * c[2]


def derive_shades(part_id: str, base) -> list:
    """The colours of every shade of `part_id` for the main colour `base`: each other shade keeps
    the same lightness relation to the main colour that the original art has (darker shades are
    multiplied down, lighter ones are blended toward white), so the texture stays."""
    originals = _PART[part_id][2]
    base = _rgb(base)
    out = [base]
    lb = max(1.0, _lum(originals[0]))
    for orig in originals[1:]:
        k = _lum(orig) / lb
        if k <= 1.0:
            out.append(_rgb(tuple(v * k for v in base)))
        else:
            out.append(_rgb(tuple(v + (255 - v) * (k - 1.0) * 0.5 for v in base)))
    return out


def default_colors(part_id: str) -> list:
    return [tuple(c) for c in _PART[part_id][2]]


# ── the current skin ──────────────────────────────────────────────────────────

_colors: dict = {}      # part id -> [rgb per shade]
_linked: dict = {}      # part id -> True: editing the main shade recomputes the other shades
_path: Path | None = None
_changed = False        # set by commit(); consumed by whoever must rebuild the sprites


def _reset_all_state() -> None:
    _colors.clear()
    _linked.clear()
    for pid in PART_IDS:
        _colors[pid] = default_colors(pid)
        _linked[pid] = True


_reset_all_state()


def ensure_loaded(path) -> None:
    """Load the saved skin from `path` once (later calls with the same path do nothing)."""
    global _path
    path = Path(path)
    if _path is not None and _path == path:
        return
    _path = path
    _reset_all_state()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        for pid in PART_IDS:
            saved = raw.get("colors", {}).get(pid)
            want = len(_PART[pid][2])
            if isinstance(saved, list) and len(saved) == want:
                _colors[pid] = [_rgb(c) for c in saved]
            _linked[pid] = bool(raw.get("linked", {}).get(pid, True))
    except Exception:
        pass                                   # no file yet / damaged: the original look
    _load_library()


def save() -> None:
    if _path is None:
        return
    try:
        _path.parent.mkdir(parents=True, exist_ok=True)
        data = {"colors": {pid: [list(c) for c in _colors[pid]] for pid in PART_IDS},
                "linked": dict(_linked)}
        _path.write_text(json.dumps(data, indent=2), encoding="utf-8")
    except Exception:
        pass


def commit() -> None:
    """The skin was changed for good: write it and tell the game to rebuild the sprites."""
    global _changed
    save()
    _changed = True


def consume_changed() -> bool:
    global _changed
    was, _changed = _changed, False
    return was


# ── the library of named skins ────────────────────────────────────────────────

MAX_SKINS = 30
MAX_NAME = 18
_library: dict = {}      # name -> {"colors": {part id: [rgb ...]}, "linked": {part id: bool}}


def _lib_file() -> Path | None:
    return None if _path is None else _path.with_name("skin_library.json")


def _load_library() -> None:
    _library.clear()
    f = _lib_file()
    if f is None:
        return
    try:
        raw = json.loads(f.read_text(encoding="utf-8"))
        for name, snap in raw.get("skins", {}).items():
            _library[str(name)[:MAX_NAME]] = _clean_snapshot(snap)
    except Exception:
        pass


def _write_library() -> None:
    f = _lib_file()
    if f is None:
        return
    try:
        f.parent.mkdir(parents=True, exist_ok=True)
        data = {"skins": {n: {"colors": {p: [list(c) for c in s["colors"][p]] for p in PART_IDS},
                              "linked": dict(s["linked"])} for n, s in _library.items()}}
        f.write_text(json.dumps(data, indent=2), encoding="utf-8")
    except Exception:
        pass


def _clean_snapshot(snap: dict) -> dict:
    """A snapshot with every part present (a skin saved before a part existed gets its original)."""
    colors, linked = {}, {}
    for pid in PART_IDS:
        saved = snap.get("colors", {}).get(pid)
        want = len(_PART[pid][2])
        colors[pid] = ([_rgb(c) for c in saved] if isinstance(saved, list) and len(saved) == want
                       else default_colors(pid))
        linked[pid] = bool(snap.get("linked", {}).get(pid, True))
    return {"colors": colors, "linked": linked}


def library_names() -> list:
    return list(_library.keys())


def library_colors(name: str) -> dict:
    return _library[name]["colors"]


def clean_name(name: str) -> str:
    return " ".join(str(name).split())[:MAX_NAME]


def unique_name(name: str) -> str:
    name = clean_name(name) or "Skin"
    if name not in _library:
        return name
    i = 2
    while True:
        cand = clean_name(f"{name[:MAX_NAME - 4]} {i}")
        if cand not in _library:
            return cand
        i += 1


def library_save(name: str) -> bool:
    """Store the skin being edited under `name` (overwrites that name). False if the library is full."""
    name = clean_name(name)
    if not name or (name not in _library and len(_library) >= MAX_SKINS):
        return False
    _library[name] = _clean_snapshot(snapshot())
    _write_library()
    return True


def library_load(name: str) -> None:
    """Put a stored skin into the skin being edited. (It is worn once it is saved in the editor.)"""
    if name in _library:
        restore(_clean_snapshot(_library[name]))


def library_delete(name: str) -> None:
    if _library.pop(name, None) is not None:
        _write_library()


def library_rename(old: str, new: str) -> bool:
    new = clean_name(new)
    if old not in _library or not new or (new != old and new in _library):
        return False
    _library[new] = _library.pop(old) if new != old else _library[old]
    _write_library()
    return True


# ── reading / editing ─────────────────────────────────────────────────────────

def get_colors(part_id: str) -> list:
    return list(_colors[part_id])


def is_linked(part_id: str) -> bool:
    return bool(_linked[part_id])


def set_linked(part_id: str, value: bool) -> None:
    _linked[part_id] = bool(value)


def set_shade(part_id: str, shade: int, rgb) -> None:
    """Set one shade. The main shade also re-derives the others while the part is linked."""
    rgb = _rgb(rgb)
    if shade == 0 and _linked[part_id] and len(_colors[part_id]) > 1:
        _colors[part_id] = derive_shades(part_id, rgb)
    else:
        _colors[part_id][shade] = rgb


def reset_part(part_id: str) -> None:
    _colors[part_id] = default_colors(part_id)
    _linked[part_id] = True


def reset_all() -> None:
    _reset_all_state()


def is_default() -> bool:
    return all([tuple(c) for c in _colors[p]] == default_colors(p) for p in PART_IDS)


def snapshot() -> dict:
    return {"colors": {p: list(_colors[p]) for p in PART_IDS}, "linked": dict(_linked)}


def restore(snap: dict) -> None:
    for p in PART_IDS:
        _colors[p] = list(snap["colors"][p])
        _linked[p] = snap["linked"][p]


def active_mapping() -> dict:
    """{original rgb: new rgb} of the skin being worn / edited right now."""
    return mapping_for(_colors)


def mapping_for(colors: dict) -> dict:
    """{original rgb: new rgb} for a colour table {part id: [rgb per shade]} (only the colours that
    differ from the original art, plus the eye-white mark which must always turn back)."""
    mapping = {}
    for pid in PART_IDS:
        for orig, new in zip(_PART[pid][2], colors[pid]):
            if pid == "eyewhite":
                mapping[EYE_MARK] = tuple(new)        # always: the marked pixels must turn back
            elif tuple(new) != tuple(orig):
                mapping[tuple(orig)] = tuple(new)
    return mapping


# ── loading the art (marks the eye whites) ───────────────────────────────────

_RAW_CACHE: dict = {}      # path -> the image with its eye whites marked (copied on every use)


def _mark_eye_whites(surf: pygame.Surface) -> pygame.Surface:
    """Give the white pixels that touch a blue pupil the private EYE_MARK colour. Iron tools and
    sword swishes use the same white, but they never touch a pupil."""
    w, h = surf.get_size()
    pupils, whites = set(), []
    for y in range(h):
        for x in range(w):
            c = surf.get_at((x, y))
            if not c.a:
                continue
            rgb = (c.r, c.g, c.b)
            if rgb == _PUPIL:
                pupils.add((x, y))
            elif rgb == _WHITE:
                whites.append((x, y))
    if not pupils or not whites:
        return surf
    out = surf.copy()
    for x, y in whites:
        if any((x + dx, y + dy) in pupils for dx in (-1, 0, 1) for dy in (-1, 0, 1)):
            out.set_at((x, y), (EYE_MARK[0], EYE_MARK[1], EYE_MARK[2], 255))
    return out


def load_image(path, size=None) -> pygame.Surface:
    """Same as core.image_loader.load_image, but the eye whites come back marked (EYE_MARK).
    Use it for the hero's art; recolor() turns the mark into the chosen eye colour."""
    from dungeonscraft.core import image_loader
    key = str(path)
    base = _RAW_CACHE.get(key)
    if base is None:
        base = _mark_eye_whites(image_loader.load_image(Path(path)))
        _RAW_CACHE[key] = base
    img = base.copy()
    if size is not None:
        img = pygame.transform.scale(img, size)
    return img


def load_frames(directory, template: str, indices, scale: int = 1) -> list:
    """Same as core.image_loader.load_frames, with marked eye whites (a fresh list each time)."""
    frames = []
    for i in indices:
        img = load_image(Path(directory) / template.format(i))
        if scale != 1:
            img = pygame.transform.scale(img, (img.get_width() * scale, img.get_height() * scale))
        frames.append(img)
    return frames


# ── recolouring surfaces ──────────────────────────────────────────────────────

def recolor(surf: pygame.Surface, mapping: dict | None = None) -> pygame.Surface:
    """A recoloured COPY of `surf` (the original is never modified: sprites are shared).
    Done in two passes through unused temporary colours so a new colour that happens to equal
    another original colour is not converted a second time."""
    if mapping is None:
        mapping = active_mapping()
    if not mapping:
        return surf
    try:
        out = surf.copy()
        px = pygame.PixelArray(out)
        temps = []
        for i, (src, dst) in enumerate(mapping.items()):
            tmp = (3, 251, 100 + i)
            px.replace(src, tmp)
            temps.append((tmp, dst))
        for tmp, dst in temps:
            px.replace(tmp, dst)
        px.close()
        return out
    except Exception:
        return _recolor_slow(surf, mapping)


def _recolor_slow(surf: pygame.Surface, mapping: dict) -> pygame.Surface:
    """Pixel by pixel; only used if PixelArray is unavailable for this surface."""
    out = surf.copy()
    w, h = out.get_size()
    for y in range(h):
        for x in range(w):
            c = out.get_at((x, y))
            new = mapping.get((c.r, c.g, c.b)) if c.a else None
            if new is not None:
                out.set_at((x, y), (new[0], new[1], new[2], c.a))
    return out


def map_surfaces(obj, fn):
    """Apply `fn` to every Surface inside dicts / lists / tuples; returns the rebuilt structure."""
    if isinstance(obj, pygame.Surface):
        return fn(obj)
    if isinstance(obj, dict):
        return {k: map_surfaces(v, fn) for k, v in obj.items()}
    if isinstance(obj, list):
        return [map_surfaces(v, fn) for v in obj]
    if isinstance(obj, tuple):
        return tuple(map_surfaces(v, fn) for v in obj)
    return obj


# ── presets and randomising (used by the editor) ──────────────────────────────

_GENERIC = (
    (255, 255, 255), (200, 200, 205), (161, 153, 153), (110, 105, 110), (60, 58, 64), (20, 20, 24),
    (170, 40, 40), (225, 90, 50), (235, 170, 50), (240, 220, 90), (130, 190, 70), (50, 140, 70),
    (40, 160, 160), (60, 130, 220), (40, 70, 160), (120, 80, 200), (190, 90, 190), (230, 130, 170),
    (150, 100, 60), (110, 70, 40), (75, 50, 35), (210, 180, 130), (30, 90, 60), (90, 30, 40),
)
PRESETS = {
    "skin": ((255, 224, 205), (245, 205, 180), (230, 180, 150), (213, 164, 164), (198, 140, 105),
             (165, 105, 79), (140, 85, 60), (110, 66, 45), (80, 50, 36), (165, 205, 150),
             (150, 190, 225), (190, 190, 200)),
    "hair": ((25, 20, 20), (60, 35, 20), (99, 60, 30), (99, 16, 8), (170, 50, 25), (225, 190, 110),
             (240, 230, 200), (150, 150, 155), (235, 235, 240), (50, 90, 200), (230, 110, 170),
             (60, 160, 80)),
    "eyewhite": ((255, 255, 255), (235, 235, 225), (215, 215, 220), (240, 225, 170), (255, 200, 200),
                 (190, 255, 200), (180, 230, 255), (255, 240, 120), (255, 120, 80), (60, 60, 70),
                 (20, 20, 20), (200, 140, 255)),
    "eyes": ((6, 118, 204), (40, 160, 70), (110, 65, 30), (150, 110, 40), (140, 150, 160),
             (140, 70, 200), (200, 40, 40), (230, 160, 30), (20, 20, 20), (20, 170, 170)),
}


def presets_for(part_id: str) -> tuple:
    return PRESETS.get(part_id, _GENERIC)


def randomize() -> None:
    """A random but reasonable look: natural skin / hair / eyes, any colour for the clothes."""
    import colorsys
    for pid in PART_IDS:
        if pid in PRESETS:
            set_shade(pid, 0, random.choice(PRESETS[pid]))
        else:
            h = random.random()
            s = random.uniform(0.15, 0.85)
            v = random.uniform(0.30, 0.90)
            r, g, b = colorsys.hsv_to_rgb(h, s, v)
            set_shade(pid, 0, (r * 255, g * 255, b * 255))
        _linked[pid] = True