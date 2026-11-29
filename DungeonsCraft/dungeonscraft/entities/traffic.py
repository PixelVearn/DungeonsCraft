"""
traffic.py
----------
Crowd etiquette for villagers and guards: how two elves SHARE a doorway, a
narrow street or a patrol route instead of pushing each other into a deadlock.

Why they got stuck before
~~~~~~~~~~~~~~~~~~~~~~~~~
Every villager planned its own A* route as if it were alone in the world, then
walked it in a straight line. Two elves meeting head-on both pushed forward and
the (symmetric) separation push shoved them apart with exactly the same
strength -- a perfect stalemate, forever. Nothing ever decided WHO gives way.

What this module adds (cheapest rule first, harsher ones only when stuck)
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~
1. KEEP RIGHT   Somebody in my way -> bend my heading to my right, like traffic.
                Two elves meeting in open space both do it and simply pass.
2. DOOR GATES   A door (or any one-tile-wide gap) works like a one-way valve:
                elves going the SAME way stream through together, elves coming
                the OTHER way wait for them to clear it (and a side that has
                waited too long gets the next turn).
3. YIELDING     If I am what's blocking somebody with higher priority (or they
                are blocking me and they outrank me) I walk to a "pull-over"
                tile that is off their route and wait for them to pass.
                Priority: fighting guard > fleeing > guard > walker > loiterer,
                and whoever has waited longest slowly gains rank, so nobody
                starves. A stable per-villager tie-break means two elves can
                never both decide "the other one should move".
4. REPLAN       Still stuck after ~1.4 s -> re-run A* with the elves around me
                treated as walls for a moment (go AROUND the idle one).
5. GHOST        Still stuck after ~3.2 s -> walk through the other elf for one
                second. Guarantees nobody is ever stuck for good.

No pygame import here on purpose, so the logic is easy to unit-test. The elves
are duck-typed (rect.center, tile_size, vid, ...); positions are plain tuples.
"""
from __future__ import annotations

import math
import zlib
from collections import deque

NEAR_TILES = 2.5            # who counts as "around me"
BLOCK_RANGE_TILES = 1.15    # somebody this close in front of me is in my way
KEEP_RIGHT_TILES = 0.95     # ...and I only swerve once they are this close
HOLD_S = 0.8                # a door reservation lapses this long after its last refresh
RELEASE_TILES = 0.9         # ...and is given up once the holder is this far past the tile
TURN_AFTER_S = 1.5          # an opposing side that has waited this long blocks NEW same-way entrants
WAITER_MEMORY_S = 2.5       # ...and is remembered this long even while it steps aside
YIELD_AFTER_S = 0.25        # blocked this long -> the lower-priority elf steps aside
YIELD_HOLD_S = 0.6          # a yielding elf waits at least this long before resuming
REPATH_AFTER_S = 1.4        # blocked this long -> route around the others
REPATH_FIXED_S = 0.5        # ...sooner if the blocker cannot move (asleep, swinging a sword)
AVOID_S = 2.0               # how long the "others are walls" route is kept
GHOST_AFTER_S = 3.2         # held up this long (in total, see _State.frustration) -> pass through for GHOST_S
GHOST_S = 1.0
BFS_DEPTH = 8
BFS_NODES = 160
GRID_CELL_TILES = 4         # size of the per-frame lookup cells (must be > NEAR_TILES)


def _norm(x: float, y: float):
    m = math.hypot(x, y)
    return (x / m, y / m) if m > 1e-9 else (0.0, 0.0)


class _State:
    """Per-elf traffic memory (stored on the elf as `_tr`)."""

    def __init__(self, vid: str):
        # stable tie-break in [0,1): crc32 (unlike hash()) is the same on every run
        self.tiebreak = (zlib.crc32(str(vid).encode()) % 997) / 997.0
        self.last_c = None
        self.intent = (0.0, 0.0)
        self.moving_t = 99.0        # seconds since this elf last wanted to move
        self.blocked_t = 0.0        # how long somebody has been in its way
        self.blocked_by = None
        self.frustration = 0.0      # seconds spent held up / stepping aside; drains slowly, so two elves
                                    # that keep taking turns to give way still end up in GHOST
        self.yield_t = 0.0
        self.yield_path: list = []
        self.wait_bonus = 0.0       # priority gained by being made to wait
        self.avoid_t = 0.0
        self.avoid_tiles: frozenset = frozenset()
        self.ghost_t = 0.0
        self.held: set = set()      # door / gap tiles this elf has reserved
        self.gate_wait_t = 0.0      # how long it has been held up at a door / gap


def _fixed(v) -> bool:
    """Cannot step aside right now (asleep, swinging, being knocked back...)."""
    return bool(getattr(v, "sleeping", False) or getattr(v, "_in_bed", False)
                or getattr(v, "attacking", False) or getattr(v, "dying", False)
                or getattr(v, "_knock_t", 0) > 0 or getattr(v, "_busy_t", 0) > 0
                or getattr(v, "provoked", False))


class Traffic:
    """One per VillageManager. All the state of one elf lives on the elf."""

    def __init__(self):
        self.res: dict = {}            # tile -> {"dir": (dx, dy), "holders": {elf: expires_at}}
        self.pending: dict = {}        # tile -> {elf: [dir, waiting_since, last_seen]}
        self._choke_cache: dict = {}
        self._choke_t = -99.0
        self._grid = None              # (crowd, cell_px, {cell: [(index, elf)]}) -- see begin_frame

    # ── per-frame lookup of who is close ────────────────────────────────
    def begin_frame(self, crowd, ts) -> None:
        """Index the living villagers of `crowd` by area for this frame.  _near() and separation()
        then only look at the villagers in the 3x3 cells around an elf instead of at EVERY monster
        in the loaded world (that was n*n work per frame in a crowded city / castle).

        It is only a shortlist: distances are still measured on the live positions, and the
        shortlist keeps the order of `crowd`, so the answers are exactly the same as a full scan.
        Without begin_frame() (unit tests) everything falls back to scanning `crowd`."""
        cell = GRID_CELL_TILES * ts
        cells: dict = {}
        for i, n in enumerate(crowd):
            if getattr(n, "is_villager", False) and not getattr(n, "dying", False):
                cx, cy = n.rect.center
                cells.setdefault((cx // cell, cy // cell), []).append((i, n))
        self._grid = (crowd, cell, cells)

    def end_frame(self) -> None:
        self._grid = None

    def _shortlist(self, crowd, cx, cy):
        """The elves of `crowd` that can be within a few tiles of (cx, cy), in crowd order."""
        g = self._grid
        if g is None or g[0] is not crowd:
            return crowd
        _, cell, cells = g
        gx, gy = cx // cell, cy // cell
        found = []
        for ax in (gx - 1, gx, gx + 1):
            for ay in (gy - 1, gy, gy + 1):
                lst = cells.get((ax, ay))
                if lst:
                    found.extend(lst)
        found.sort(key=lambda e: e[0])
        return [n for _, n in found]

    # ── small helpers ───────────────────────────────────────────────────
    @staticmethod
    def state(v) -> _State:
        st = getattr(v, "_tr", None)
        if st is None:
            st = _State(getattr(v, "vid", id(v)))
            v._tr = st
        return st

    @staticmethod
    def ghosting(v) -> bool:
        st = getattr(v, "_tr", None)
        return st is not None and st.ghost_t > 0

    def priority(self, v) -> float:
        if _fixed(v):
            return 1e6                 # can't move: everybody else works around it
        st = self.state(v)
        p = 0.0
        if getattr(v, "panic_t", 0) > 0:
            p += 50
        if getattr(v, "is_guard", False):
            p += 100 if getattr(v, "mode", "") == "fight" else 20
        if getattr(v, "mode", "") in ("to_bed", "to_work", "to_plaza"):
            p += 3                     # has somewhere to be
        if getattr(v, "mode", "") == "to_bell":
            p += 30                    # running to raise the alarm: make way
        if st.moving_t >= 0.3:
            p -= 25                    # standing around gives way to people going somewhere
        if st.held:
            p += 8                     # already committed to a doorway
        return p + min(st.wait_bonus, 6.0) + st.tiebreak

    def _is_choke(self, t, blocked, is_door) -> bool:
        """A door, or a gap only one elf wide (walls / props on both sides)."""
        r = self._choke_cache.get(t)
        if r is None:
            x, y = t
            if is_door is not None and is_door(x, y):
                r = True
            elif blocked(x, y):
                r = False
            else:
                r = bool((blocked(x - 1, y) and blocked(x + 1, y))
                         or (blocked(x, y - 1) and blocked(x, y + 1)))
            self._choke_cache[t] = r
        return r

    def _near(self, v, crowd, cx, cy, ts):
        out = []
        lim = NEAR_TILES * ts
        for n in self._shortlist(crowd, cx, cy):
            if n is v or not getattr(n, "is_villager", False) or getattr(n, "dying", False):
                continue
            ncx, ncy = n.rect.center
            d = math.hypot(ncx - cx, ncy - cy)
            if d < lim:
                out.append((d, n))
        return out

    # ── door reservations ───────────────────────────────────────────────
    # res[tile] = {"dir": (dx, dy), "holders": {elf: expires_at}}
    # pending[tile] = {elf: [dir, waiting_since, last_seen]}
    def _pass_dir(self, v, st, tile, me, cx, cy, ts, blocked):
        """Which way is `v` going THROUGH this gap? Works along the gap's own axis, so
        a diagonal approach to a door still counts as 'north' or 'south'."""
        x, y = tile
        if blocked(x - 1, y) and blocked(x + 1, y):
            axis = 1                                   # walls left+right: you pass vertically
        elif blocked(x, y - 1) and blocked(x, y + 1):
            axis = 0
        else:
            axis = 0 if abs(st.intent[0]) >= abs(st.intent[1]) else 1
        comp = st.intent[axis]
        if abs(comp) < 0.25:                           # not really heading along it: use position
            comp = ((tile[axis] + 0.5) * ts) - (cx if axis == 0 else cy)
        sgn = 1 if comp >= 0 else -1
        return (sgn, 0) if axis == 0 else (0, sgn)

    def _live_holders(self, tile, now):
        r = self.res.get(tile)
        if r is None:
            return None
        r["holders"] = {h: e for h, e in r["holders"].items()
                        if e > now and not getattr(h, "dying", False)}
        if not r["holders"]:
            del self.res[tile]
            return None
        return r

    def _release_all(self, v, st):
        for t in list(st.held):
            r = self.res.get(t)
            if r is not None:
                r["holders"].pop(v, None)
                if not r["holders"]:
                    del self.res[t]
            self.pending.get(t, {}).pop(v, None)
        st.held.clear()

    def _release_far(self, v, st, me, cx, cy, ts):
        for t in list(st.held):
            r = self.res.get(t)
            if r is None or v not in r["holders"]:
                st.held.discard(t)
                continue
            far = math.hypot((t[0] + 0.5) * ts - cx, (t[1] + 0.5) * ts - cy) > RELEASE_TILES * ts
            if t != me and far:
                del r["holders"][v]
                if not r["holders"]:
                    del self.res[t]
                st.held.discard(t)

    def _claim(self, v, st, tile, me, cx, cy, now, ts, blocked):
        """None = granted; otherwise an elf holding the gap against me."""
        d = self._pass_dir(v, st, tile, me, cx, cy, ts, blocked)
        r = self._live_holders(tile, now)
        pend = self.pending.setdefault(tile, {})
        if r is not None and v not in r["holders"]:
            opposed = r["dir"] != d
            # a side that has waited a while gets the next turn: no new entrants the same way
            starved = any(pd != d and now - since > TURN_AFTER_S and now - seen < WAITER_MEMORY_S
                          for w, (pd, since, seen) in pend.items() if w is not v)
            if opposed or starved:
                # An important elf (fleeing / fighting) may barge in on a gap nobody is inside yet.
                mine = self.priority(v)
                inside = any(math.hypot((tile[0] + 0.5) * ts - h.rect.centerx,
                                        (tile[1] + 0.5) * ts - h.rect.centery) <= 0.7 * ts
                             for h in r["holders"])
                if not (opposed and not inside and all(mine > self.priority(h) + 10 for h in r["holders"])):
                    e = pend.get(v)
                    if e is None or e[0] != d:
                        pend[v] = [d, now, now]
                    else:
                        e[2] = now
                    return next(iter(r["holders"]))
                for h in list(r["holders"]):
                    self.state(h).held.discard(tile)
                del self.res[tile]
                r = None
        if r is None:
            r = self.res[tile] = {"dir": d, "holders": {}}
        r["holders"][v] = now + HOLD_S
        st.held.add(tile)
        pend.pop(v, None)
        return None

    def _gate(self, v, st, me, cx, cy, now, ts, blocked, is_door):
        """(may_proceed, holder). Refreshes my own reservation, claims the next gap."""
        if self._is_choke(me, blocked, is_door):       # physically in it: it's mine
            r = self._live_holders(me, now)
            if r is None:
                r = self.res[me] = {"dir": self._pass_dir(v, st, me, me, cx, cy, ts, blocked), "holders": {}}
            r["holders"][v] = now + HOLD_S
            st.held.add(me)
        path = getattr(v, "_path", None) or []
        if path:
            t = (int(path[0][0]), int(path[0][1]))
            if t != me and self._is_choke(t, blocked, is_door):
                holder = self._claim(v, st, t, me, cx, cy, now, ts, blocked)
                return (holder is None), holder
        return True, None

    # ── yielding ────────────────────────────────────────────────────────
    def _pull_over(self, v, n, me, blocked, is_door, w, h, ts, occupied):
        """Nearest tile that is off `n`'s route and is not itself a doorway, as a
        list of tiles to walk (or None). Never routes THROUGH n's route, so in a
        corridor the answer is naturally "back out the way you came"."""
        nt = (int(n.rect.centerx) // ts, int(n.rect.centery) // ts)
        keep = {nt}
        for t in (getattr(n, "_path", None) or [])[:4]:
            keep.add((int(t[0]), int(t[1])))
        if len(keep) == 1:                       # route unknown: assume it walks straight on
            ix, iy = self.state(n).intent
            for k in (1, 2, 3):
                keep.add((nt[0] + round(ix * k), nt[1] + round(iy * k)))
        zone = {(x + dx, y + dy) for (x, y) in keep for dx in (-1, 0, 1) for dy in (-1, 0, 1)}
        prev = {me: None}
        q = deque([(me, 0)])
        goal = None
        while q:
            t, d = q.popleft()
            if t != me and t not in zone and t not in occupied and not self._is_choke(t, blocked, is_door):
                goal = t
                break
            if d >= BFS_DEPTH or len(prev) > BFS_NODES:
                continue
            for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                nb = (t[0] + dx, t[1] + dy)
                if nb in prev or not (0 <= nb[0] < w and 0 <= nb[1] < h):
                    continue
                if blocked(*nb) or nb in keep or nb in occupied:
                    continue
                prev[nb] = t
                q.append((nb, d + 1))
        if goal is None:
            return None
        path = []
        t = goal
        while t != me:
            path.append(t)
            t = prev[t]
        path.reverse()
        return path

    @staticmethod
    def _follow_yield(st, cx, cy, ts):
        while st.yield_path:
            tx, ty = st.yield_path[0]
            dx, dy = (tx + 0.5) * ts - cx, (ty + 0.5) * ts - cy
            if math.hypot(dx, dy) <= 0.35 * ts:
                st.yield_path.pop(0)
                continue
            return _norm(dx, dy)
        return (0.0, 0.0)

    # ── public API ──────────────────────────────────────────────────────
    def wrap_blocked(self, v, blocked):
        """`blocked` for A*: while REPLAN is active the elves beside me count as walls."""
        st = getattr(v, "_tr", None)
        if st is None or st.avoid_t <= 0 or not st.avoid_tiles:
            return blocked
        av = st.avoid_tiles
        return lambda x, y, _b=blocked, _a=av: _b(x, y) or (x, y) in _a

    def separation(self, v, move, crowd, ts):
        """Replacement for the old symmetric push. While walking only the SIDEWAYS
        part is applied -- it can nudge me round somebody but never cancels my
        forward motion (that cancelling was the head-on stalemate)."""
        st = self.state(v)
        if st.ghost_t > 0:
            return (0.0, 0.0)
        cx, cy = v.rect.center
        px = py = 0.0
        for n in self._shortlist(crowd, cx, cy):
            if n is v or not getattr(n, "is_villager", False) or getattr(n, "dying", False):
                continue
            if self.ghosting(n):
                continue
            ncx, ncy = n.rect.center
            dx, dy = cx - ncx, cy - ncy
            d = math.hypot(dx, dy)
            if d >= 0.75 * ts:
                continue
            if d < 1e-6:                          # exactly on top: a FIXED direction per elf
                a = 6.2831853 * st.tiebreak
                px += math.cos(a)
                py += math.sin(a)
            else:
                k = 1.0 - d / (0.75 * ts)
                px += dx / d * k
                py += dy / d * k
        mag = math.hypot(move[0], move[1])
        if mag > 1e-6:
            ix, iy = move[0] / mag, move[1] / mag
            dot = px * ix + py * iy
            px -= ix * dot
            py -= iy * dot
        return (px, py)

    def steer(self, v, move, dt, crowd, blocked, is_door, w, h, now):
        """Adjust this frame's desired `move` (x, y) so it plays nicely with the
        others. `blocked` must be the plain (door-opening) tile test."""
        st = self.state(v)
        ts = v.tile_size
        cx, cy = v.rect.center
        mx, my = float(move[0]), float(move[1])
        mag = math.hypot(mx, my)
        moved = 0.0 if st.last_c is None else math.hypot(cx - st.last_c[0], cy - st.last_c[1])
        st.last_c = (cx, cy)
        if mag > 1e-6:
            st.intent = (mx / mag, my / mag)
            st.moving_t = 0.0
        else:
            st.intent = (0.0, 0.0)
            st.moving_t += dt
        me = (int(cx) // ts, int(cy) // ts)
        if now - self._choke_t > 0.5:             # doors open/close, blocks get placed
            self._choke_cache.clear()
            self._choke_t = now
            for t in list(self.pending):                # forget elves that stopped waiting
                self.pending[t] = {w: e for w, e in self.pending[t].items() if now - e[2] < WAITER_MEMORY_S + 0.5}
                if not self.pending[t]:
                    del self.pending[t]
        if st.avoid_t > 0:
            st.avoid_t -= dt

        # 5. GHOST ------------------------------------------------------
        if st.ghost_t > 0:
            st.ghost_t -= dt
            self._release_all(v, st)
            st.blocked_t, st.blocked_by = 0.0, None
            return (mx, my)

        near = self._near(v, crowd, cx, cy, ts)
        self._release_far(v, st, me, cx, cy, ts)
        occupied = {(int(n.rect.centerx) // ts, int(n.rect.centery) // ts) for _, n in near}
        occupied.discard(me)

        # Who is in my way? (somebody ahead, inside ~60 degrees of my heading)
        blocker = None
        cause = None                      # who is actually holding me up this frame
        if mag > 1e-6:
            ix, iy = st.intent
            best = 1e9
            for d, n in near:
                if d <= 0 or d > BLOCK_RANGE_TILES * ts:
                    continue
                ncx, ncy = n.rect.center
                if ((ncx - cx) * ix + (ncy - cy) * iy) / d < 0.5:
                    continue
                sn = self.state(n)
                if sn.moving_t < 0.3 and sn.intent[0] * ix + sn.intent[1] * iy > 0.5:
                    continue                      # walking the same way: a queue, not a blockage
                if d < best:
                    best, blocker = d, n
            if blocker is not None and moved < getattr(v, "speed", 40.0) * dt * 0.3:
                cause = blocker

        # 2. DOOR GATES -------------------------------------------------
        if st.yield_t <= 0:
            ok, gate_holder = self._gate(v, st, me, cx, cy, now, ts, blocked, is_door)
            if ok:
                st.gate_wait_t = 0.0
            elif mag > 1e-6:
                st.gate_wait_t += dt
                close = math.hypot(gate_holder.rect.centerx - cx, gate_holder.rect.centery - cy) <= 1.6 * ts
                # In my way if it is right here, or if it is itself held up (two elves each
                # holding the gap the other needs: only the priority rules can break that).
                if cause is None and (close or self.state(gate_holder).gate_wait_t > 0.2):
                    cause = gate_holder
                mx = my = 0.0
                mag = 0.0

        # One update of the "how long have I been held up" clock per frame.
        if cause is not None:
            st.blocked_t += dt
            st.blocked_by = cause
        else:
            st.blocked_t = max(0.0, st.blocked_t - 2.0 * dt)
            if st.blocked_t <= 0.0:
                st.blocked_by = None

        if cause is not None or st.yield_t > 0:
            st.frustration += dt
        else:
            st.frustration = max(0.0, st.frustration - 0.5 * dt)

        # 5. GHOST ------------------------------------------------------
        if st.frustration > GHOST_AFTER_S:
            st.ghost_t = GHOST_S
            st.frustration = 0.0
            st.blocked_t, st.blocked_by, st.yield_t = 0.0, None, 0.0
            self._release_all(v, st)
            return (float(move[0]), float(move[1]))

        # 3. YIELDING ---------------------------------------------------
        waiters = [n for _, n in near
                   if self.state(n).blocked_by is v and self.state(n).blocked_t > YIELD_AFTER_S]
        if st.yield_t > 0:
            st.yield_t -= dt
            if any(self.state(n).blocked_by is v and self.state(n).blocked_t > 0.05 for _, n in near):
                st.yield_t = max(st.yield_t, 0.5)
            st.wait_bonus = min(6.0, st.wait_bonus + dt)
        else:
            st.wait_bonus = max(0.0, st.wait_bonus - 0.5 * dt)
            if not _fixed(v):
                mine = self.priority(v)
                cause = None
                for n in waiters:                 # somebody important is waiting on ME
                    if self.priority(n) > mine:
                        cause = n
                        break
                if cause is None and st.blocked_by is not None and st.blocked_t > YIELD_AFTER_S \
                        and not _fixed(st.blocked_by) and self.priority(st.blocked_by) > mine:
                    cause = st.blocked_by         # I'm in the way of somebody who outranks me
                if cause is not None:
                    path = self._pull_over(v, cause, me, blocked, is_door, w, h, ts, occupied)
                    if path:
                        st.yield_path = path
                        st.yield_t = YIELD_HOLD_S
                        self._release_all(v, st)
                        if hasattr(v, "_path"):
                            v._path = []          # re-plan from wherever I end up
                    else:
                        st.frustration += 2.0 * dt       # nowhere to step aside to: escalate faster
        if st.yield_t > 0:
            ux, uy = self._follow_yield(st, cx, cy, ts)
            return (ux, uy)

        # 4. REPLAN around the others ------------------------------------
        if st.blocked_by is not None:
            thr = REPATH_FIXED_S if _fixed(st.blocked_by) else REPATH_AFTER_S
            if st.blocked_t > thr and st.avoid_t <= 0:
                st.avoid_t = AVOID_S
                st.avoid_tiles = frozenset(occupied)
                if hasattr(v, "_path"):
                    v._path = []

        # 1. KEEP RIGHT -------------------------------------------------
        if blocker is not None and mag > 1e-6:
            ix, iy = st.intent
            bd = math.hypot(blocker.rect.centerx - cx, blocker.rect.centery - cy)
            if bd <= KEEP_RIGHT_TILES * ts or st.blocked_t > 0:
                rx, ry = -iy, ix                  # my right-hand side (screen coords, y down)
                for sgn in (1.0, -1.0):           # right first; the left if a wall is in the way
                    ux, uy = _norm(ix + rx * 0.9 * sgn, iy + ry * 0.9 * sgn)
                    if self._clear(cx + ux * 0.7 * ts, cy + uy * 0.7 * ts, ts, blocked):
                        return (ux * mag, uy * mag)
        return (mx, my)

    @staticmethod
    def _clear(px, py, ts, blocked) -> bool:
        """Is the spot at pixel (px, py) free of walls, with a little room around it?"""
        r = 0.25 * ts
        for ox, oy in ((0, 0), (-r, -r), (r, -r), (-r, r), (r, r)):
            if blocked(int((px + ox) // ts), int((py + oy) // ts)):
                return False
        return True