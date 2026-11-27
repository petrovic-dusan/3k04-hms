"""Time source.  Hides where time comes from (real, skip-able for demos, or fake
for tests), so the 1 s, 5 s, 10 s and 120 s requirements can be exercised
without waiting."""
from __future__ import annotations

import time
from abc import ABC, abstractmethod


class Clock(ABC):
    @abstractmethod
    def now(self) -> float:
        """Epoch seconds, used to timestamp log entries (NFR-AUD-02)."""

    @abstractmethod
    def monotonic(self) -> float:
        """Steady seconds that never go backwards, used for every deadline."""

    @abstractmethod
    def advance(self, seconds: float) -> None:
        """Move time forward (demo time-skip, or a test step)."""


class SystemClock(Clock):
    """Real time, plus an offset so a demo can skip ahead (e.g. past a lockout)."""

    def __init__(self) -> None:
        self._offset = 0.0

    def now(self) -> float:
        return time.time() + self._offset

    def monotonic(self) -> float:
        return time.monotonic() + self._offset

    def advance(self, seconds: float) -> None:
        self._offset += seconds


class FakeClock(Clock):
    """Time that moves only when told to; used by the tests and scripted demos."""

    def __init__(self, start: float = 1_800_000_000.0) -> None:
        self._t = start

    def now(self) -> float:
        return self._t

    def monotonic(self) -> float:
        return self._t

    def advance(self, seconds: float) -> None:
        self._t += seconds
