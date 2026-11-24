"""
minecart_rules.py
-----------------
The rules of the MINECART as plain Python (no pygame), so they can be tested without the game.
GamePanel owns the carts in the world (placing, riding, drawing, levers); this file is how a
single cart moves along the rails.

How it plays -- modelled on Minecraft:
  * a cart only ever sits ON a rail; it follows the rail's shape (straight, corner) and stops at
    the end of a line or where the track is broken;
  * nothing drives it: left alone it only COASTS and slowly stops (friction);
  * a LEVER next to the track acts like a powered rail -- lever ON boosts a cart within reach
    up to full speed, lever OFF brakes it;
  * a rider can give it a gentle push along the rail (like pushing a cart in Minecraft);
  * hitting it breaks it and gives the minecart item back.

Rails here are the auto-tiled symbols of world/object_registry.RAIL_SYMBOLS. Each one is open
on two sides (or one, for an end cap); the cart enters through one open side and leaves through
the other, which is what makes corners turn it.
"""
from __future__ import annotations

N, E, S, W = "N", "E", "S", "W"
OPPOSITE = {N: S, S: N, E: W, W: E}
VECTOR = {N: (0, -1), E: (1, 0), S: (0, 1), W: (-1, 0)}

# Which sides of its cell each rail symbol is open on (see object_registry: rTL = open S+E ...).
RAIL_OPENINGS: dict[str, tuple[str, ...]] = {
    "rH": (E, W), "rHM": (E, W), "rHL": (E,), "rHR": (W,),
    "rV": (N, S), "rVM": (N, S), "rVT": (S,), "rVB": (N,),
    "rTL": (S, E), "rTR": (S, W), "rBL": (N, E), "rBR": (N, W),
}
# Corner pieces and the way their curve leans ("/" or "\"), which picks the inclined cart frame.
CORNER_SLANT = {"rTL": "/", "rBR": "/", "rTR": "\\", "rBL": "\\"}

# ── numbers (tiles and seconds) ──────────────────────────────────────────────
MAX_SPEED = 8.0           # tiles / second at full boost
BOOST_ACCEL = 6.0         # lever ON: speeds up like a powered rail
BRAKE_DECEL = 14.0        # lever OFF: brakes like an unpowered powered rail
FRICTION = 1.2            # coasting: slows down by this much per second
PUSH_SPEED = 2.5          # what a rider's push gives
LEVER_POWER_RADIUS = 3    # a lever this close (tiles) to the cart powers / brakes it

# Sheet frames (assets/objects/minecart_sheet_16x16.png, 4 frames of 16x16)
FRAME_VERTICAL = 0        # narrow, seen from the end: travelling up / down
FRAME_HORIZONTAL = 1      # wide, side on: travelling left / right
FRAME_INCLINED = {"/": 2, "\\": 3}   # on a corner (swap these two if they look reversed)


def openings(symbol) -> tuple[str, ...]:
    return RAIL_OPENINGS.get(symbol, ())


def axis_of(directions) -> str | None:
    """"h" / "v" when every direction is horizontal / vertical, else None."""
    ds = set(directions)
    if ds and ds <= {E, W}:
        return "h"
    if ds and ds <= {N, S}:
        return "v"
    return None


class Minecart:
    """One cart: the cell it is in (tx, ty), how far it is toward the next cell (t, 0..1), the
    direction it heads (None = at rest on a cell centre) and its speed in tiles / second."""

    def __init__(self, tx: int, ty: int):
        self.tx = tx
        self.ty = ty
        self.dir: str | None = None
        self.last_dir: str | None = None      # the way it last went (a restart prefers it)
        self.t = 0.0
        self.speed = 0.0
        self.rider = False

    # -- where it is ----------------------------------------------------------
    def center_tiles(self) -> tuple[float, float]:
        """Centre of the cart in tile units (x, y)."""
        x, y = self.tx + 0.5, self.ty + 0.5
        if self.dir is not None:
            vx, vy = VECTOR[self.dir]
            x += vx * self.t
            y += vy * self.t
        return x, y

    def nearest_cell(self) -> tuple[int, int]:
        if self.dir is not None and self.t >= 0.5:
            vx, vy = VECTOR[self.dir]
            return self.tx + vx, self.ty + vy
        return self.tx, self.ty

    def shift_cells(self, dx_tiles: int, dy_tiles: int) -> None:
        """The loaded map window slid: keep the same place relative to the tiles."""
        self.tx -= dx_tiles
        self.ty -= dy_tiles

    # -- remembering it ---------------------------------------------------------------
    def snapshot(self) -> tuple:
        """Everything that says where the cart is and how it moves (to undo a blocked step)."""
        return (self.tx, self.ty, self.dir, self.last_dir, self.t, self.speed)

    def restore(self, snap: tuple) -> None:
        self.tx, self.ty, self.dir, self.last_dir, self.t, self.speed = snap

    def to_dict(self) -> dict:
        """The MOTION of the cart for a save file. Its cell is saved by the caller as a stable
        world tile (local tile numbers change whenever the map window slides). A cart that
        stopped part-way between two rails keeps that exact spot (dir + t)."""
        return {"dir": self.dir, "last_dir": self.last_dir,
                "t": round(self.t, 4), "speed": round(self.speed, 3)}

    def apply_dict(self, d: dict) -> None:
        """Inverse of to_dict. Tolerates a damaged or hand-edited save: anything odd becomes
        'at rest in the middle of its cell'."""
        def _dir(v):
            return v if v in VECTOR else None
        try:
            direction = _dir(d.get("dir"))
            t = min(0.9999, max(0.0, float(d.get("t", 0.0))))
            speed = min(MAX_SPEED, max(0.0, float(d.get("speed", 0.0))))
        except (TypeError, ValueError, AttributeError):
            direction, t, speed = None, 0.0, 0.0
        self.last_dir = _dir(d.get("last_dir")) if isinstance(d, dict) else None
        self.dir = direction
        self.t = t if direction is not None else 0.0
        self.speed = speed if direction is not None else 0.0

    # -- the track ahead ---------------------------------------------------------
    def _accepts(self, tx: int, ty: int, d: str, rail_at) -> bool:
        """Does the cell reached from (tx, ty) by going `d` have a rail open toward us?"""
        vx, vy = VECTOR[d]
        return OPPOSITE[d] in openings(rail_at(tx + vx, ty + vy))

    def _can_go(self, d: str, rail_at) -> bool:
        return d in openings(rail_at(self.tx, self.ty)) and self._accepts(self.tx, self.ty, d, rail_at)

    def _stop(self) -> None:
        if self.dir is not None:
            self.last_dir = self.dir
        self.dir = None
        self.speed = 0.0
        self.t = 0.0

    # -- starting / pushing ------------------------------------------------------
    def launch(self, rail_at, prefer: str | None = None, strict: bool = False) -> bool:
        """Pick a direction for a cart at rest on a cell centre (the way it last went if the
        track allows it, else the first way the track leads). False when it has nowhere to go.

        `strict` (a lever's boost): a cart that has run before only carries on the way it was
        heading -- one parked at the end of a line is NOT sent back by the lever, like a powered
        rail in Minecraft; a rider pushes it back the other way instead."""
        if self.dir is not None:
            return True
        if self.t != 0.0:
            return False
        options = [d for d in openings(rail_at(self.tx, self.ty)) if self._can_go(d, rail_at)]
        if not options:
            return False
        if strict and self.last_dir is not None and self.last_dir not in options:
            return False
        for want in (prefer, self.last_dir):
            if want in options:
                self.dir = want
                return True
        self.dir = options[0]
        return True

    def reverse(self) -> None:
        """Turn around where it stands (it may be part-way between two cells)."""
        if self.dir is None:
            return
        vx, vy = VECTOR[self.dir]
        if self.t > 0.0:
            self.tx += vx
            self.ty += vy
            self.t = 1.0 - self.t
        self.dir = OPPOSITE[self.dir]

    def push(self, d: str, rail_at, speed: float = PUSH_SPEED) -> bool:
        """A rider pushes along `d`. Starts a cart at rest, speeds a slow one up, or turns a slow
        one round; a cart already moving fast is not affected. True if the push was used."""
        if self.dir is None:
            if self.t == 0.0 and self._can_go(d, rail_at):
                self.dir = d
                self.speed = max(self.speed, speed)
                return True
            return False
        if d == self.dir:
            self.speed = max(self.speed, speed)
            return True
        if d == OPPOSITE[self.dir] and self.speed <= PUSH_SPEED + 0.1:
            self.reverse()
            self.speed = max(self.speed, speed)
            return True
        return False

    # -- one frame -----------------------------------------------------------------
    def step(self, dt: float, rail_at, power: str | None = None) -> None:
        """Advance dt seconds. `power`: "boost" (a lever is ON nearby), "brake" (a lever nearby
        is OFF) or None (coast). rail_at(tx, ty) -> a RAIL_SYMBOLS symbol or None."""
        if power == "boost":
            if self.dir is None:
                self.launch(rail_at, strict=True)
            if self.dir is not None:
                self.speed = min(MAX_SPEED, self.speed + BOOST_ACCEL * dt)
        elif power == "brake":
            self.speed = max(0.0, self.speed - BRAKE_DECEL * dt)
        else:
            self.speed = max(0.0, self.speed - FRICTION * dt)
        if self.dir is None or self.speed <= 0.0:
            return
        dist = self.speed * dt
        for _ in range(64):                      # a cell per pass; a frame never crosses 64
            if dist <= 1e-9:
                return
            remain = 1.0 - self.t
            if dist < remain:
                self.t += dist
                return
            dist -= remain
            vx, vy = VECTOR[self.dir]
            self.tx += vx
            self.ty += vy
            self.t = 0.0
            if not self._arrive(rail_at):
                return

    def _arrive(self, rail_at) -> bool:
        """Reached the centre of a cell: choose the way on. False when the cart has to stop
        (end of the line, broken track, nothing to follow)."""
        opens = openings(rail_at(self.tx, self.ty))
        came_from = OPPOSITE[self.dir]
        if came_from not in opens:
            self._stop()                          # the rail under us is gone / does not fit
            return False
        outs = [d for d in opens if d != came_from]
        if not outs:
            self._stop()                          # an end cap: the line ends here
            return False
        nxt = outs[0]
        if not self._accepts(self.tx, self.ty, nxt, rail_at):
            self.dir = nxt                        # remember which way it was heading, then stop
            self._stop()
            return False
        self.dir = nxt
        return True

    # -- how to draw it ----------------------------------------------------------------
    def frame_index(self, rail_at) -> int:
        """Which of the 4 sheet frames to draw: end-on while travelling up/down, side-on while
        travelling left/right, and an inclined one when it is on / about to take a corner."""
        cx, cy = self.nearest_cell()
        sym = rail_at(cx, cy)
        if sym in CORNER_SLANT:
            return FRAME_INCLINED[CORNER_SLANT[sym]]
        axis = axis_of((self.dir,)) if self.dir is not None else axis_of(openings(sym))
        if axis is None:
            axis = axis_of(openings(rail_at(self.tx, self.ty))) or "h"
        return FRAME_VERTICAL if axis == "v" else FRAME_HORIZONTAL