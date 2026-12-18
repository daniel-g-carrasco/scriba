"""The reader's policy and lifecycle without Teams or a desktop."""
import contextlib
import io
import threading
import unittest
from unittest.mock import Mock

import _setup  # noqa: F401
from scriba.app import teams
from scriba.core.teams import tile_name


class CaptureTest(unittest.TestCase):
    def test_own_tile_counts_without_being_used_for_names(self):
        reader = teams.Reader.__new__(teams.Reader)
        reader._user32 = Mock()
        reader._user32.IsIconic.return_value = False
        reader._user32.GetDpiForWindow.return_value = 192
        reader._call_windows = lambda: [(123, "")]
        bounds = (0, 0, 80, 60)
        own = tile_name("Video personale, Ada Example, Microfono disattivato")
        other = tile_name("Cora Example, Microfono disattivato")
        reader._elements = lambda _hwnd: teams.teams.Window(True, tiles=((own, bounds), (other, bounds)))
        reader._window, reader._policy = None, teams.CapturePolicy()
        reader._window_text = lambda _hwnd: "Example | Microsoft Teams"
        reader._rect = lambda _hwnd: bounds
        reader._uncovered = lambda _hwnd, _bounds: True
        reader._capture = Mock(return_value=bytes((90, 80, 70, 0)) * 80 * 60)
        sides = (.05, .85, .94, .96)
        bands = (None, teams.teams.Band(.85, 3, 4), teams.teams.Band(.94, 3, 4), teams.teams.Band(.96, 3, 4))
        with unittest.mock.patch.object(teams.teams, "border", return_value=teams.teams.Border(sides, True, bands)) as border:
            reading = reader.read()
        self.assertEqual(reading.people, 2)
        self.assertEqual(reading.active, ("Cora Example",))
        self.assertEqual((reading.tiles, reading.capture_source, reading.covered), (2, "print-window", False))
        self.assertEqual(reading.border_sides, sides)
        self.assertEqual(reading.border_bands, bands)
        border.assert_called_once_with(unittest.mock.ANY, 80, 60, 320, bounds, dpi=192)
        self.assertEqual(reading.remote_names, ("Cora Example",))
        reader._capture.return_value = None
        unavailable = reader.read()
        self.assertEqual(unavailable.state, "unavailable")
        self.assertEqual(unavailable.remote_names, ("Cora Example",))

    def test_minimized_and_absent_meetings_never_capture(self):
        reader = teams.Reader.__new__(teams.Reader)
        reader._user32 = Mock()
        reader._call_windows = lambda: [(123, "")]
        reader._elements = lambda hwnd: teams.teams.Window(True, tiles=((teams.teams.Person("Ada Example"), (0, 0, 80, 60)),))
        reader._window, reader._policy = None, teams.CapturePolicy()
        reader._capture = Mock()
        reader._user32.IsIconic.return_value = True
        self.assertEqual(reader.read().state, "minimized")
        reader._capture.assert_not_called()
        reader._elements = lambda hwnd: teams.teams.Window()
        self.assertEqual(reader.read().state, "no-meeting")
        reader._capture.assert_not_called()

    def test_black_and_stale_prints_need_an_uncovered_screen(self):
        policy = teams.CapturePolicy()
        good, changed, black = bytes((90, 80, 70, 0)) * 20, bytes((80, 70, 60, 0)) * 20, bytes(80)
        self.assertIsNone(policy.choose(black, None))
        self.assertEqual(policy.choose(good, good), good)
        self.assertIsNone(policy.choose(good, None))
        self.assertEqual(policy.choose(changed, None), changed)
        self.assertIsNone(policy.choose(changed, None))
        self.assertEqual(policy.choose(black, good), good)

    def test_first_covered_frame_is_not_claimed_to_be_fresh(self):
        self.assertIsNone(teams.CapturePolicy().choose(bytes((80, 70, 60, 0)) * 20, None))

    def test_follow_reports_failures_and_closes_on_the_same_thread(self):
        stop, readings = threading.Event(), []

        class Reader:
            closed = False
            def read(self):
                if not readings:
                    raise OSError("invented failure")
                return teams.Reading("ready", ("Ada Example",), 2)
            def close(self):
                self.closed = True

        reader = Reader()
        def told(reading):
            readings.append(reading)
            if len(readings) == 2:
                stop.set()
        teams.follow(told, stop, every=0.001, opener=lambda: reader)
        self.assertEqual([r.state for r in readings], ["unavailable", "ready"])
        self.assertEqual([r.error for r in readings], [True, False])
        self.assertTrue(reader.closed)

    def test_an_element_gone_while_read_is_a_missed_reading_not_an_error_in_the_log(self):
        # 04/12/2026: hundreds of "property: 0x80040201" lines in errors.log, one per tile that left mid-reading
        with self.assertRaises(teams.com.ElementGone):
            teams.com._checked(-2147220991, "property")                  # UIA_E_ELEMENTNOTAVAILABLE
        with self.assertRaises(OSError) as other:
            teams.com._checked(-2147024891, "property")                  # E_ACCESSDENIED: a real failure
        self.assertNotIsInstance(other.exception, teams.com.ElementGone)
        stop, readings = threading.Event(), []
        reader = Mock()
        reader.covered = None
        reader.read.side_effect = [teams.com.ElementGone("property", 0x80040201), OSError("invented failure"),
                                   teams.Reading("ready", ("Ada Example",), 2)]

        def told(reading):
            readings.append(reading)
            if len(readings) == 3:
                stop.set()
        with unittest.mock.patch.object(teams, "complain") as said:
            self.assertTrue(teams.follow(told, stop, every=0.001, opener=lambda: reader))
        self.assertEqual([(r.state, r.error) for r in readings],
                         [("unavailable", False), ("unavailable", True), ("ready", False)])
        said.assert_called_once()
        self.assertEqual(said.call_args.args[0], "reading Teams observations")

    def test_a_window_that_cannot_be_opened_is_one_error_and_said_with_its_code(self):
        # 11/12/2026: no name, no title and no people for a whole meeting, and nothing told to the user
        def refused():
            teams.com._checked(-2147467259, "CreatePropertyCondition")      # E_FAIL
        readings = []
        with contextlib.redirect_stderr(io.StringIO()) as trace:
            followed = teams.follow(readings.append, threading.Event(), every=0.001, opener=refused)
        self.assertFalse(followed)                  # the recorder then says the call's window is not read
        self.assertEqual([(r.state, r.error) for r in readings], [("unavailable", True)])
        self.assertIn("opening Teams observations: ComError [CreatePropertyCondition, hresult 0x80004005]",
                      trace.getvalue())

    def test_a_timeout_of_teams_is_a_failure_with_its_code_in_the_log(self):
        # 14/12/2026: "FindAll: 0x80131505", UIA_E_TIMEOUT: Teams did not answer; rare, so it stays in the log
        stop, readings = threading.Event(), []
        reader = Mock()
        reader.covered = None
        reader.read.side_effect = [teams.com.ComError("FindAll", 0x80131505), teams.Reading("ready", ("Ada Example",), 2)]

        def told(reading):
            readings.append(reading)
            if len(readings) == 2:
                stop.set()
        with contextlib.redirect_stderr(io.StringIO()) as trace:
            teams.follow(told, stop, every=0.001, opener=lambda: reader)
        self.assertEqual([(r.state, r.error) for r in readings], [("unavailable", True), ("ready", False)])
        self.assertIn("reading Teams observations: ComError [FindAll, hresult 0x80131505]", trace.getvalue())
        self.assertNotIn("Ada Example", trace.getvalue())

    def test_end_requires_a_seen_meeting_and_six_consecutive_absences(self):
        states = (["no-meeting"] * 6 + ["ready"] + ["no-meeting"] * 5 + ["unavailable", "minimized"]
                  + ["no-meeting"] * 8)
        replies = iter(teams.Reading(state) for state in states)
        reader = Mock()
        reader.read.side_effect = replies
        stop, seen = threading.Event(), []

        def told(reading):
            seen.append(reading.state)
            if len(seen) == len(states):
                stop.set()

        teams.follow(told, stop, every=0.001, opener=lambda: reader)
        self.assertEqual([i for i, state in enumerate(seen) if state == "ended"], [19])
