"""Frame profiler: phases add up, idle closes a frame, worst-frame tracking, report/dump."""
import time

from dungeonscraft.core.profiler import FrameProfiler, NULL_PROFILER, PHASES


def _frame(p, sleeps, idle=0.0):
    """Simulate one frame: idle wait, then each (phase, seconds)."""
    time.sleep(idle); p.mark("idle")
    for phase, s in sleeps.items():
        time.sleep(s); p.mark(phase)


def test_phases_are_charged_and_add_up():
    p = FrameProfiler(history=50)
    for _ in range(12):
        _frame(p, {"update": 0.004, "world": 0.002, "entities": 0.001,
                   "lighting": 0.001, "hud": 0.001, "flip": 0.001}, idle=0.003)
    p.mark("idle")                                  # closes the last simulated frame
    avg = p.averages()
    assert set(avg) == {"idle", *PHASES}
    assert avg["update"] > avg["world"] > avg["flip"]          # ordering follows the sleeps
    assert 3.5 < avg["update"] < 8.0
    assert 2.5 < avg["idle"] < 7.0
    assert p.frames() == 12


def test_empty_profiler_is_safe():
    p = FrameProfiler()
    assert p.averages() == {} and p.frames() == 0 and p.worst() == (0.0, "")
    assert "no frames" in p.report()


def test_worst_frame_finds_the_spike_and_ignores_idle():
    p = FrameProfiler()
    for i in range(10):
        _frame(p, {"update": 0.020 if i == 6 else 0.001, "world": 0.001}, idle=0.030)  # idle must not count
    p.mark("idle")
    ms, phase = p.worst()
    assert phase == "update" and 18 < ms < 60


def test_history_is_bounded():
    p = FrameProfiler(history=5)
    for _ in range(40):
        _frame(p, {"update": 0.0005})
    assert p.frames() == 5


def test_report_and_dump(tmp_path):
    p = FrameProfiler()
    for _ in range(5):
        _frame(p, {"update": 0.002, "world": 0.001, "flip": 0.001})
    p.mark("idle")
    text = p.report("display 1920x1080")
    assert "display 1920x1080" in text and "update" in text and "worst frame" in text
    f = tmp_path / "saves" / "frame_profile.txt"
    p.dump_every(f, seconds=60)                     # parent dir missing -> must not raise
    f.parent.mkdir()
    p._last_dump = None
    p.dump_every(f, seconds=60)
    assert f.read_text(encoding="utf-8") == p.report("")
    f.write_text("x"); p.dump_every(f, seconds=60)  # inside the interval -> not rewritten
    assert f.read_text() == "x"


def test_null_profiler_accepts_everything():
    NULL_PROFILER.mark("update"); NULL_PROFILER.dump_every("x")
    assert NULL_PROFILER.averages() == {} and NULL_PROFILER.report() == ""


def test_f3_overlay_cost_is_reported_separately():
    p = FrameProfiler()
    for _ in range(8):
        _frame(p, {"update": 0.002, "hud": 0.001, "debug": 0.004, "flip": 0.001})
    p.mark("idle")
    avg = p.averages()
    assert avg["debug"] > avg["hud"]                     # the overlay is its own phase
    text = p.report()
    assert "the F3 overlay itself" in text and "without the overlay" in text
    game_line = next(l for l in text.splitlines() if l.strip().startswith("game"))
    game_ms = float(game_line.split()[1])
    total = sum(avg[k] for k in PHASES)
    assert abs(game_ms - (total - avg["debug"])) < 0.02  # game total excludes the overlay