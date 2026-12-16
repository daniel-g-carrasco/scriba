import unittest
from dataclasses import asdict, replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import _setup  # noqa: F401

from scriba.app import finishing
from scriba.app.finishing import CutProposal, Estimate


class EstimateTest(unittest.TestCase):
    def test_estimate_uses_the_excerpt_duration_for_refining(self):
        estimate = Estimate(None, 600, 2, 1)
        estimate.step("waiting")
        before = estimate.snapshot().remaining
        estimate.use_excerpt(120)
        self.assertAlmostEqual(estimate.snapshot().remaining, before / 5)

    def test_work_and_observed_rate_update_a_single_bar(self):
        with TemporaryDirectory() as folder:
            speed_file = Path(folder) / "speeds.json"
            now = [0.0]
            estimate = Estimate(speed_file, 60, 3, 1, timer=lambda: now[0])
            estimate.step("joining")
            before = estimate.snapshot()
            now[0] += before.remaining * 3
            self.assertTrue(estimate.snapshot().slow)
            estimate.report(.5)
            partial = estimate.snapshot().fraction
            self.assertGreater(partial, before.fraction)
            estimate.report(.4)
            self.assertEqual(estimate.snapshot().fraction, partial)
            estimate.step("mixing")
            self.assertGreater(estimate.snapshot().fraction, partial)
            estimate.complete()
            self.assertEqual(estimate.snapshot().fraction, 1)
            self.assertIn("joining", speed_file.read_text(encoding="utf-8"))


class CutProposalTest(unittest.TestCase):
    def test_whole_recording_answer_wins_before_the_deadline(self):
        with patch.object(finishing, "wall_time", return_value=8):
            choice = CutProposal.create((10, 30), 60, (10, 30))
            self.assertEqual(choice.left(), 120)
            self.assertIsNone(choice.selection())
        with patch.object(finishing, "wall_time", return_value=127):
            self.assertTrue(choice.accepts((0, 60)))
            answered = replace(choice, answer=(0, 60))
            self.assertFalse(answered.accepts((10, 30)))
        with patch.object(finishing, "wall_time", return_value=128):
            self.assertEqual(answered.selection(), (0, 60))

    def test_a_legacy_subsecond_cut_has_the_same_limits_on_disk_and_when_answered(self):
        choice = CutProposal.create((0.0001, 0.0002), 0.6, None)
        self.assertEqual(CutProposal.load(asdict(choice)), choice)
        for interval in ((0, 0.7), (0.5, 0.5), (False, 0.2), (0.2, float("nan"))):
            self.assertFalse(choice.accepts(interval))
            with self.assertRaises(ValueError):
                CutProposal.load({**asdict(choice), "answer": interval})

    def test_after_two_minutes_the_call_is_kept(self):
        with patch.object(finishing, "wall_time", return_value=8):
            choice = CutProposal.create((10, 30), 60, (10, 30))
        loaded = CutProposal.load(asdict(choice))
        with patch.object(finishing, "wall_time", return_value=128):
            self.assertFalse(loaded.accepts((0, 60)))
            self.assertEqual(loaded.selection(), (10, 30))
