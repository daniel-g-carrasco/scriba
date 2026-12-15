# SPDX-License-Identifier: GPL-3.0-or-later
"""Reduce a mono, signed 16-bit little-endian PCM stream to time columns."""

from __future__ import annotations

from array import array
from sys import byteorder

PCM_MAX = 32768


def peaks(read_frames, frames: int, columns: int) -> tuple[tuple[int, int], ...]:
    """Return one minimum and maximum per equal span, padding a short stream with silence."""
    if frames < 1 or columns < 1:
        return ()
    columns = min(columns, frames)
    result = []
    previous = 0
    for index in range(1, columns + 1):
        end = index * frames // columns
        count = end - previous
        samples = array("h", read_frames(count))
        if byteorder != "little":
            samples.byteswap()
        low, high = min(samples, default=0), max(samples, default=0)
        if len(samples) < count:
            low, high = min(low, 0), max(high, 0)
        result.append((low, high))
        previous = end
    return tuple(result)


def display_peaks(peaks, columns: int):
    """Fit the envelope to the display, keeping transients when columns merge."""
    count = len(peaks)
    for index in range(columns if count else 0):
        first = index * count // columns
        last = max(first + 1, (index + 1) * count // columns)
        span = peaks[first:last]
        yield min(low for low, _ in span) / PCM_MAX, max(high for _, high in span) / PCM_MAX
