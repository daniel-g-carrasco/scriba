"""The two ends of a recording selection are shared by the stop and edit views."""

import unittest

import _setup  # noqa: F401
from scriba.core.trim_range import Selection


class TrimRangeTest(unittest.TestCase):
    def test_handles_clamp_without_crossing(self):
        bars = Selection(120, 25, 102)
        bars.move("start", 35)
        bars.move("end", 101)
        self.assertEqual(bars.interval, (35, 101))
        bars.move("start", 110)
        self.assertLess(bars.start, bars.end)
        bars.move("end", 500)
        self.assertEqual(bars.end, 120)
