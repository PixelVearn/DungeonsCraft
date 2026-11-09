"""
profiler.py
-----------
Tiny frame-time profiler.  No pygame, no dependencies, ~0.05 ms per frame.

The game loop calls  profiler.mark("name")  at a few fixed points.  Every call
charges the time since the PREVIOUS mark to `name`, so the marks form one
unbroken chain and the phases always add up to the whole frame:

    idle      waiting inside clock.tick() for the FPS cap (spare CPU time)
    update    input + all game logic (monsters, water, chunks, spawning ...)
    world     ground tiles, objects, water, lava
    entities  dropped items, monsters, sheep, player, particles
    lighting  the night / torch darkness overlay
    hud       hotbar, inventory, tooltips, debug overlay, cursor
    flip      pygame.display.flip()

The F3 debug overlay shows the averages and, while it is open, a text copy is
written to  saves/frame_profile.txt  so the numbers are easy to copy.
"""
from __future__ import annotations

import time
from collections import deque
from pathlib import Path

PHASES = ("update", "world", "entities", "lighting", "hud", "flip")   # real work
IDLE = "idle"                                                         # not work


class FrameProfiler:
    def __init__(self, history: int = 120):
        self._clock = time.perf_counter
        self._last = self._clock()
        self._cur: dict[str, float] = {}
        self._hist: deque = deque(maxlen=max(1, history))
        self._last_dump = 0.0

    # ── recording ────────────────────────────────────────────────────
    def mark(self, name: str) -> None:
        """Charge the time since the previous mark() to `name`.
        "idle" is always the first mark of a frame, so it also closes the previous one."""
        now = self._clock()
        if name == IDLE and self._cur:
            self._hist.append(self._cur)
            self._cur = {}
        self._cur[name] = self._cur.get(name, 0.0) + (now - self._last)
        self._last = now

    # ── reading ──────────────────────────────────────────────────────
    def frames(self) -> int:
        return len(self._hist)

    def averages(self) -> dict[str, float]:
        """Mean milliseconds per frame for idle + every phase ({} until a frame was recorded)."""
        n = len(self._hist)
        if n == 0:
            return {}
        return {k: 1000.0 * sum(f.get(k, 0.0) for f in self._hist) / n
                for k in (IDLE,) + PHASES}

    def worst(self) -> tuple[float, str]:
        """(work ms, biggest phase) of the most expensive recent frame, idle excluded."""
        best_ms, best_phase = 0.0, ""
        for f in self._hist:
            work = sum(v for k, v in f.items() if k != IDLE)
            if work > best_ms:
                best_ms = work
                best_phase = max((k for k in f if k != IDLE), key=lambda k: f[k], default="")
        return best_ms * 1000.0, best_phase

    def report(self, extra: str = "") -> str:
        avg = self.averages()
        if not avg:
            return "no frames recorded yet\n"
        work = sum(avg[k] for k in PHASES)
        worst_ms, worst_phase = self.worst()
        lines = []
        if extra:
            lines.append(extra)
        lines.append(f"average of the last {self.frames()} frames (milliseconds)")
        for k in PHASES:
            lines.append(f"  {k:<9}{avg[k]:7.2f}")
        lines.append(f"  {'work':<9}{work:7.2f}   -> could reach about {1000.0 / work:.0f} FPS" if work > 0 else "  work      0.00")
        lines.append(f"  {'idle':<9}{avg[IDLE]:7.2f}   (spare time spent waiting for the FPS cap)")
        lines.append(f"  worst frame: {worst_ms:.1f} ms ({worst_phase})")
        return "\n".join(lines) + "\n"

    def dump_every(self, path, seconds: float = 2.0, extra: str = "") -> None:
        """Write report() to `path`, at most once per `seconds`. Never raises."""
        now = self._clock()
        if now - self._last_dump < seconds:
            return
        self._last_dump = now
        try:
            Path(path).write_text(self.report(extra), encoding="utf-8")
        except Exception:
            pass


class _NullProfiler:
    """Do-nothing stand-in so code never has to check whether a profiler exists."""
    def mark(self, name: str) -> None: pass
    def frames(self) -> int: return 0
    def averages(self) -> dict: return {}
    def worst(self) -> tuple: return (0.0, "")
    def report(self, extra: str = "") -> str: return ""
    def dump_every(self, *a, **k) -> None: pass


NULL_PROFILER = _NullProfiler()
