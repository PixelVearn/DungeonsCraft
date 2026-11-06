"""
Generates the lava sound effects into ../assets/sound/ (44.1 kHz, stereo, 16-bit wav).

    python tools/make_lava_sounds.py

    lava_pop.wav     a bubble bursting on the surface (random pops near lava)
    lava_hiss.wav    water hitting lava / a fire being put out (steam hiss)
    lava_burn.wav    sizzle: an item burns up, you catch fire
    lava_bucket.wav  thick molten gurgle: filling / emptying a lava bucket

There is no ambient lava loop: near lava the game plays random pops from
lava_bubble_1.wav / lava_bubble_4.wav / lava_pop.wav.  Re-run this script to regenerate (deterministic).
"""
import wave
from pathlib import Path

import numpy as np

SR = 44100
OUT = Path(__file__).resolve().parent.parent / "assets" / "sound"


def _lp(x, n):                       # moving-average low-pass
    return np.convolve(x, np.ones(n) / n, mode="same")


def _env(t, attack, tau):
    return np.minimum(1.0, t / max(attack, 1e-4)) * np.exp(-t / tau)


def _write(name, mono, stereo_spread=0.0, peak=0.85, seed=0):
    mono = np.asarray(mono, dtype=np.float64)
    mono = mono / (np.max(np.abs(mono)) + 1e-9) * peak
    n = len(mono)
    fade = min(int(0.01 * SR), n // 4)
    mono[-fade:] *= np.linspace(1, 0, fade)                    # no click at the end
    if stereo_spread:
        d = int(stereo_spread * SR)
        right = np.concatenate([np.zeros(d), mono[:n - d]]) if d else mono
        st = np.stack([mono, right], axis=1)
    else:
        st = np.stack([mono, mono], axis=1)
    data = (np.clip(st, -1, 1) * 32767).astype("<i2")
    with wave.open(str(OUT / name), "wb") as w:
        w.setnchannels(2); w.setsampwidth(2); w.setframerate(SR)
        w.writeframes(data.tobytes())
    print(f"wrote {name}  {n / SR:.2f}s")


def lava_pop():
    rng = np.random.default_rng(1)
    t = np.arange(int(0.30 * SR)) / SR
    f = 130 + 520 * (1 - np.exp(-t / 0.035))                   # pitch rises like a rising bubble
    tone = np.sin(2 * np.pi * np.cumsum(f) / SR) * _env(t, 0.004, 0.05)
    pop = _lp(rng.standard_normal(len(t)), 14) * _env(t, 0.001, 0.012) * 0.5
    wet = _lp(rng.standard_normal(len(t)), 60) * _env(t, 0.01, 0.09) * 0.9
    return tone * 1.6 + pop + wet


def lava_hiss():
    rng = np.random.default_rng(2)
    t = np.arange(int(0.95 * SR)) / SR
    n = rng.standard_normal(len(t))
    hiss = (_lp(n, 3) - _lp(n, 22)) * _env(t, 0.02, 0.28)     # band-passed noise = steam
    body = _lp(n, 30) * _env(t, 0.02, 0.18) * 0.6
    crackle = np.zeros(len(t))
    for i in rng.integers(0, len(t) // 2, 28):
        crackle[i] = rng.uniform(0.5, 1.2)
    crackle = _lp(crackle, 7) * _env(t, 0.001, 0.4)
    return hiss * 0.9 + body + crackle * 1.5


def lava_burn():
    rng = np.random.default_rng(3)
    t = np.arange(int(0.55 * SR)) / SR
    n = rng.standard_normal(len(t))
    sizzle = (_lp(n, 3) - _lp(n, 18)) * _env(t, 0.005, 0.16) * (0.5 + 0.5 * np.sign(np.sin(2 * np.pi * 55 * t + 3 * n[0])))
    crack = np.zeros(len(t))
    for i in rng.integers(0, len(t) * 3 // 4, 22):
        crack[i] = rng.uniform(0.6, 1.4)
    crack = _lp(crack, 9) * _env(t, 0.001, 0.3)
    thump = np.sin(2 * np.pi * 70 * t) * _env(t, 0.003, 0.05) * 0.9
    return sizzle * 0.8 + crack * 1.6 + thump


def lava_bucket():
    rng = np.random.default_rng(4)
    t = np.arange(int(0.75 * SR)) / SR
    wob = 1 + 0.25 * np.sin(2 * np.pi * 7 * t)
    base = (np.sin(2 * np.pi * 88 * t * wob) + 0.6 * np.sin(2 * np.pi * 132 * t * wob)) * _env(t, 0.03, 0.5)
    gurgle = np.zeros(len(t))
    for start in np.linspace(0.04, 0.55, 7):                   # a few thick bubbles
        i = int(start * SR)
        seg = np.arange(int(0.09 * SR)) / SR
        ff = 110 + 330 * (1 - np.exp(-seg / 0.03))
        b = np.sin(2 * np.pi * np.cumsum(ff) / SR) * np.exp(-seg / 0.03)
        gurgle[i:i + len(b)] += b[: len(gurgle) - i] * rng.uniform(0.5, 1.0)
    mud = _lp(rng.standard_normal(len(t)), 60) * _env(t, 0.02, 0.35) * 0.8
    return base * 0.7 + gurgle * 0.8 + mud


if __name__ == "__main__":
    OUT.mkdir(exist_ok=True)
    _write("lava_pop.wav", lava_pop(), stereo_spread=0.0006)
    _write("lava_hiss.wav", lava_hiss(), stereo_spread=0.0009)
    _write("lava_burn.wav", lava_burn(), stereo_spread=0.0004)
    _write("lava_bucket.wav", lava_bucket(), stereo_spread=0.0005)