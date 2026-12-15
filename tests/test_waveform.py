# SPDX-License-Identifier: GPL-3.0-or-later
"""An envelope keeps both extrema and maps the same clock to the display."""

import io
import struct
import unittest

from _setup import shared

waveform = shared("core.waveform")


class WaveformTest(unittest.TestCase):
    def test_equal_spans_include_the_last_sample_and_keep_both_extrema(self):
        stream = io.BytesIO(struct.pack("<7h", -100, 30, -30, 21, -200, 300, 555))
        self.assertEqual(waveform.peaks(lambda n: stream.read(n * 2), 7, 3),
                         ((-100, 30), (-30, 21), (-200, 555)))

    def test_short_audio_pads_the_end_and_single_sample_columns_stay_valid(self):
        stream = io.BytesIO(struct.pack("<3h", 13, 30, 12))
        self.assertEqual(waveform.peaks(lambda n: stream.read(n * 2), 6, 3), ((13, 30), (0, 12), (0, 0)))
        self.assertEqual(waveform.peaks(lambda _n: b"\x00\x80", 1, 6), ((-32768, -32768),))

    def test_downscaling_keeps_transients_and_upscaling_repeats_the_columns(self):
        values = ((-32768, 0), (0, 16384))
        self.assertEqual(list(waveform.display_peaks(values, 1)), [(-1, .5)])
        self.assertEqual(list(waveform.display_peaks(values, 4)), [(-1, 0), (-1, 0), (0, .5), (0, .5)])
