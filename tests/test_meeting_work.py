"""The capture handoff and worker arbitration run without GTK."""

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import _setup  # noqa: F401

from scriba.app import meetings, recording, recovery
from scriba.app.meeting_work import MeetingWork, Work
from scriba.app.task import Failure


class MeetingWorkTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.queue = MeetingWork(self.root / "state")

    def test_capture_changes_have_priority_and_a_new_capture_can_run_with_a_job(self):
        first = Work("one", lambda: "finished", None)
        second = Work("two", lambda: "finished", None)
        self.assertTrue(self.queue.enqueue(first))
        self.assertFalse(self.queue.enqueue(first))
        self.assertTrue(self.queue.enqueue(second))
        self.queue.begin_capture(self.root, 2)
        self.assertIsNone(self.queue.take_next())
        self.queue.opened_capture("first capture")
        self.assertIs(self.queue.take_next(), first)
        self.queue.released_capture()
        self.queue.begin_capture(self.root, 2)
        self.queue.opened_capture("second capture")
        self.assertIsNone(self.queue.take_next())
        self.queue.finished(first)
        self.assertIs(self.queue.take_next(), second)
        self.assertEqual(self.queue.recorder, "second capture")

    def test_two_process_owners_use_the_same_worker_lock(self):
        self.queue.lock_path.parent.mkdir()
        competitor = MeetingWork(self.queue.lock_path.parent)
        with recovery.file_lock(self.queue.lock_path), self.assertRaises(recovery.Busy):
            competitor.execute(Work("other", lambda: self.fail("overlapping work"), None))

    def test_space_preflight_keeps_the_capture_reserve(self):
        self.queue.begin_capture(self.root, 2)
        with patch("scriba.app.meeting_work.shutil.disk_usage", return_value=SimpleNamespace(free=3000)):
            with self.assertRaises(Failure):
                self.queue.check_space(self.root, 2000)
            self.queue.released_capture()
            self.queue.check_space(self.root, 2000)

    def test_capture_is_not_handed_off_before_its_checkpoint_is_saved(self):
        folder = self.root / "2026-12-01 09-00-00"
        folder.mkdir()
        track = folder / "test.flac"
        track.write_bytes(b"synthetic track")
        take = recording.Take("one", "me", "Microphone", track)
        journal = recovery.Journal(folder, folder.name)
        journal.save("recording", [take], 2)
        recorder = SimpleNamespace(journal=journal, stop=lambda: [take], snapshot=lambda: "closed")
        with self.assertRaises(Failure):
            self.queue.close_capture(recorder)
        journal.auto_finish = True
        journal.save("finishing:closing", [take], 2)
        self.assertEqual(self.queue.close_capture(recorder), ([take], "closed"))
        item, = recovery.pending(self.root)
        self.assertTrue(item.auto_finish)
        item.postpone()
        item, = recovery.pending(self.root)
        self.assertFalse(item.auto_finish)
        self.assertTrue(track.exists())

    def test_two_recordings_started_in_the_same_second_keep_different_meeting_ids(self):
        date = "2026-12-01 09-00-00"
        journals = []
        for folder in (self.root / date, self.root / f"{date}_R01"):
            folder.mkdir()
            track = folder / "test.flac"
            track.write_bytes(b"synthetic track")
            journal = recovery.Journal(folder, f"{date} recording")
            journal.save("finishing:closing", [recording.Take("one", "me", "Microphone", track)], 2)
            journals.append(journal)
        self.assertNotEqual(journals[0].meeting_id, journals[1].meeting_id)
        self.assertEqual(len(meetings.catalogue(self.root)), 2)
