"""The two ends of a recording selection are shared by the stop and edit views."""

import unittest

import _setup  # noqa: F401
from scriba.core.trim_range import Selection


class TrimRangeTest(unittest.TestCase):
    def test_fields_and_handles_share_millisecond_precision(self):
        from scriba.data.timing import trim_clock
        selection = Selection(0.6, 0, 0.6)
        selection.move("start", 0.1234)
        self.assertEqual(selection.read("00:00,123", "00:00.600"), None)
        self.assertEqual(selection.interval, (0.123, 0.6))
        self.assertEqual(trim_clock(3599.9999), "1:00:00")
        self.assertEqual(Selection(12, 0, 12).read("00:05", "00:04"), "end")

    def test_handles_clamp_without_crossing(self):
        bars = Selection(120, 25, 102)
        bars.move("start", 35)
        bars.move("end", 101)
        self.assertEqual(bars.interval, (35, 101))
        bars.move("start", 110)
        self.assertLess(bars.start, bars.end)
        bars.move("end", 500)
        self.assertEqual(bars.end, 120)
