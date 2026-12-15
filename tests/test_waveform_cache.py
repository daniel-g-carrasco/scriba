# SPDX-License-Identifier: GPL-3.0-or-later
"""Only a complete envelope for the same source revision can be reused."""

import tempfile
import unittest
from pathlib import Path

from _setup import shared

cache = shared("data.waveform_cache")


class WaveformCacheTest(unittest.TestCase):
    def test_a_replacement_or_corrupt_cache_is_a_miss(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "recording.wav"
            source.write_bytes(b"old")
            stamp = cache.revision(source)
            settings = [2, 1.0]
            peaks = ((-4, 3), (0, 9))
            cache.write(source, stamp, settings, peaks)
            self.assertEqual(cache.read(source, stamp, settings, 2), peaks)
            self.assertIsNone(cache.read(source, stamp, [2, 2.0], 2))
            source.write_bytes(b"new revision")
            self.assertIsNone(cache.read(source, cache.revision(source), settings, 2))
            cache.sidecar(source).write_text("interrupted", encoding="utf-8")
            self.assertIsNone(cache.read(source, stamp, settings, 2))

    def test_a_full_envelope_of_loud_peaks_fits_the_reader(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "recording.wav"
            source.touch()
            stamp = cache.revision(source)
            peaks = ((-32768, 32767),) * 1600
            cache.write(source, stamp, [], peaks)
            self.assertEqual(cache.read(source, stamp, [], len(peaks)), peaks)
