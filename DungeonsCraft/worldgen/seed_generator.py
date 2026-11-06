"""
seed_generator.py
-----------------
Deterministic RNG built on top of Python's random.Random class.
Given the same seed, every call produces the same sequence.

Usage:
    rng = SeededRNG(12345)
    rng.randint(0, 10)      # always same result for same seed
    rng.branch("monsters")  # child RNG with a derived seed (independent)
"""

import random
import hashlib


def _seed_to_int(seed) -> int:
    """Convert any seed (int, str) to a stable integer."""
    if isinstance(seed, int):
        return seed
    # Hash string seeds to a stable 64-bit integer
    h = hashlib.sha256(str(seed).encode()).digest()
    return int.from_bytes(h[:8], "big")


class SeededRNG:
    """
    Thin wrapper around random.Random that supports branching.
    Branching lets you derive independent child RNGs for different
    subsystems (monsters, houses, caves) without one subsystem
    affecting another's sequence.
    """

    def __init__(self, seed):
        self._seed = _seed_to_int(seed)
        self._rng = random.Random(self._seed)

    @property
    def seed(self):
        return self._seed

    def branch(self, tag: str) -> "SeededRNG":
        """Return a new SeededRNG derived from this seed + a tag string."""
        combined = f"{self._seed}:{tag}"
        return SeededRNG(combined)

    # Convenience delegates
    def randint(self, a: int, b: int) -> int:
        return self._rng.randint(a, b)

    def random(self) -> float:
        return self._rng.random()

    def choice(self, seq):
        return self._rng.choice(seq)

    def shuffle(self, lst: list):
        self._rng.shuffle(lst)

    def sample(self, population, k: int):
        return self._rng.sample(population, k)

    def uniform(self, a: float, b: float) -> float:
        return self._rng.uniform(a, b)

    def chance(self, probability: float) -> bool:
        """Return True with the given probability (0.0–1.0)."""
        return self._rng.random() < probability
