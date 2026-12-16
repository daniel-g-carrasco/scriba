"""Selection in seconds on the original clock of a recording."""

from __future__ import annotations

import math
from dataclasses import dataclass

from .recording import cut_seconds


def valid_interval(start, end, duration):
    """Stored intervals keep their original precision, including subsecond cuts."""
    return all(type(n) in (float, int) and -math.inf < n < math.inf for n in (start, end, duration)) and (
        0 <= start < end <= duration)


@dataclass
class Selection:
    duration: float
    start: float
    end: float

    @property
    def interval(self) -> tuple[float, float]:
        return self.start, self.end

    def read(self, first, last):
        """Return the offending edge, leaving the last good selection intact."""
        edge = "start"
        try:
            start = cut_seconds(first)
            if not 0 <= start < self.duration:
                return edge
            edge = "end"
            end = cut_seconds(last)
        except (ValueError, OverflowError):
            return edge
        if not valid_interval(start, end, round(self.duration, 3)):
            return edge
        self.start, self.end = start, min(end, self.duration)
        return None

    def move(self, edge: str, seconds: float) -> None:
        if not math.isfinite(seconds):
            return
        seconds = round(seconds, 3)
        gap = min(0.001, self.duration)
        if edge == "start":
            self.start = max(0.0, min(seconds, round(self.end - gap, 3)))
        else:
            self.end = min(self.duration, max(seconds, round(self.start + gap, 3)))
