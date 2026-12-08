"""
settings_manager.py
-------------------
Persists display and audio settings to disk.
Settings file: <project_dir>/saves/settings.json
"""
from __future__ import annotations
import json
from pathlib import Path


_DEFAULTS: dict = {
    "music_volume":     1.0,
    "sfx_volume":       1.0,
    "fullscreen":       True,
    "display_scale":    4,        # 1=small  2=medium  3=large  4=largest
    "keyboard_layout":  "qwerty", # "qwerty" or "azerty"
    "layout_chosen":    False,    # True once picked in Settings (turns auto-detect off)
    "keybindings":      {},       # overrides — populated by InputManager
    "placement_highlight": True,  # show a valid/invalid tile square while holding a placeable
    "show_aim_arrow":   True,     # the arrow around the player that points at the mouse cursor
    "show_villager_icons": True,  # the profession badge (guard, farmer...) floating above a villager's head
    "fps_limit":        60,       # in-game frame cap; 0 = unlimited (see FPS_LIMITS)
    # On-screen notifications (Settings > Notifications). notify_all is the master switch.
    "notify_all":       True,     # every notification below
    "notify_village":   True,     # village toasts + the village-name banner
    "notify_hints":     True,     # gameplay hints: minecart, bow "No arrows!", leash...
    "notify_recipes":   True,     # "new recipe unlocked" popup
    "notify_status":    True,     # status messages: inventory full, bed, spawn point, game saved
}

# (setting key, label shown in Settings > Notifications)
NOTIFY_OPTIONS = (
    ("notify_village", "Village Notifications"),
    ("notify_hints",   "Hints (Minecart, Bow, Lead)"),
    ("notify_recipes", "Recipe Unlocked"),
    ("notify_status",  "Status (Bag Full, Bed, Saved)"),
)

# Frame caps offered in Settings, in cycling order. 0 = no cap at all.
FPS_LIMITS = (30, 60, 120, 144, 240, 0)


class SettingsManager:
    def __init__(self, project_dir: Path):
        self._path = project_dir / "saves" / "settings.json"
        self._data: dict = dict(_DEFAULTS)
        self.load()

    # ── persistence ──────────────────────────────────────────────────

    def load(self):
        try:
            raw = json.loads(self._path.read_text(encoding="utf-8"))
            for k, v in _DEFAULTS.items():
                self._data[k] = type(v)(raw.get(k, v))
            if "layout_chosen" not in raw and raw.get("keyboard_layout") == "azerty":
                self._data["layout_chosen"] = True    # older save: AZERTY was picked by hand
        except Exception:
            self._data = dict(_DEFAULTS)

    def save(self):
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            self._path.write_text(
                json.dumps(self._data, indent=2), encoding="utf-8"
            )
        except Exception:
            pass

    # ── accessors ────────────────────────────────────────────────────

    @property
    def music_volume(self) -> float:
        return float(self._data["music_volume"])

    @music_volume.setter
    def music_volume(self, v: float):
        self._data["music_volume"] = max(0.0, min(1.0, float(v)))

    @property
    def sfx_volume(self) -> float:
        return float(self._data["sfx_volume"])

    @sfx_volume.setter
    def sfx_volume(self, v: float):
        self._data["sfx_volume"] = max(0.0, min(1.0, float(v)))

    @property
    def fullscreen(self) -> bool:
        return bool(self._data["fullscreen"])

    @fullscreen.setter
    def fullscreen(self, v: bool):
        self._data["fullscreen"] = bool(v)

    @property
    def placement_highlight(self) -> bool:
        return bool(self._data.get("placement_highlight", True))

    @placement_highlight.setter
    def placement_highlight(self, v: bool):
        self._data["placement_highlight"] = bool(v)

    @property
    def show_aim_arrow(self) -> bool:
        return bool(self._data.get("show_aim_arrow", True))

    @show_aim_arrow.setter
    def show_aim_arrow(self, v: bool):
        self._data["show_aim_arrow"] = bool(v)

    @property
    def show_villager_icons(self) -> bool:
        return bool(self._data.get("show_villager_icons", True))

    @show_villager_icons.setter
    def show_villager_icons(self, v: bool):
        self._data["show_villager_icons"] = bool(v)

    @property
    def notify_all(self) -> bool:
        return bool(self._data.get("notify_all", True))

    @notify_all.setter
    def notify_all(self, v: bool):
        self._data["notify_all"] = bool(v)

    def notify_enabled(self, category: str) -> bool:
        """True if notifications of `category` (village / hints / recipes / status) may be shown."""
        if not self.notify_all:
            return False
        return bool(self._data.get("notify_" + category, True))

    def toggle_notify(self, key: str) -> bool:
        """Flip one notify_* setting by its key; returns the new value."""
        self._data[key] = not bool(self._data.get(key, True))
        return bool(self._data[key])

    @property
    def fps_limit(self) -> int:
        """In-game frame cap (0 = unlimited). Anything not in FPS_LIMITS falls back to 60."""
        v = int(self._data.get("fps_limit", 60))
        return v if v in FPS_LIMITS else 60

    @fps_limit.setter
    def fps_limit(self, v: int):
        v = int(v)
        self._data["fps_limit"] = v if v in FPS_LIMITS else 60

    @property
    def display_scale(self) -> int:
        return int(self._data["display_scale"])

    @display_scale.setter
    def display_scale(self, v: int):
        self._data["display_scale"] = max(1, min(4, int(v)))

    @property
    def keyboard_layout(self) -> str:
        return str(self._data.get("keyboard_layout", "qwerty"))

    @keyboard_layout.setter
    def keyboard_layout(self, v: str):
        self._data["keyboard_layout"] = v
        self._data["layout_chosen"] = True

    @property
    def keybindings(self) -> dict:
        return dict(self._data.get("keybindings", {}))

    @keybindings.setter
    def keybindings(self, v: dict):
        self._data["keybindings"] = dict(v)

    def raw(self) -> dict:
        """Return the live settings dict (for InputManager to hold a reference)."""
        return self._data