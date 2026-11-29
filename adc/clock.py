import time


class Clock:
    # real time plus an offset, so `sim wait` can skip ahead (lockout, idle timeout)
    def __init__(self):
        self.offset = 0.0

    def now(self):
        return time.time() + self.offset

    def monotonic(self):
        return time.monotonic() + self.offset

    def advance(self, seconds):
        self.offset += seconds
