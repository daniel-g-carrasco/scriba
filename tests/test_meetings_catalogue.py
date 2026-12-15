"""The meeting library reconciles saved sessions, recovery and local capture."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import _setup  # noqa: F401
from fake_engines import made_result

from scriba.app import meetings, recording, recovery
from scriba.app.engines import ffmpeg
from scriba.core.segments import Segment


class MeetingCatalogueTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def unfinished(self, date, *, joined=False, title="", phase="finishing:closing"):
        folder = self.root / (date + title)
        folder.mkdir()
        stem = f"{date} recording"
        take = folder / f"{stem}_microphone.flac"
        take.write_bytes(b"synthetic audio")
        source = None
        if joined:
            source = folder / f"{stem}.mka"
            source.write_bytes(b"synthetic multitrack")
        journal = recovery.Journal(folder, stem)
        journal.save(phase, [recording.Take("mic", "me", "Test mic", take)], 17, joined=source)
        return journal

    def test_library_has_one_row_for_each_recovery_and_saved_meeting(self):
        first = self.unfinished("2026-12-01 09-00-00", joined=True, title=" Sample review")
        second = self.unfinished("2026-12-02 09-00-00")
        saved = self.root / "2026-12-03 09-00-00 Archive"
        made_result(saved, saved / "missing.mka", [Segment(0, 3, "The sample is ready.")])
        orphan = self.root / "2026-12-04 09-00-00"
        orphan.mkdir()
        (orphan / f"{orphan.name} recording_microphone.flac").write_bytes(b"synthetic audio")

        with patch.object(ffmpeg, "probe", side_effect=AssertionError("library opened a recording")):
            rows = meetings.catalogue(self.root)

        self.assertEqual([row.folder for row in rows], [orphan, saved, second.folder, first.folder])
        self.assertEqual([row.state.value for row in rows], ["recover", "transcribed", "recover", "recover"])
        self.assertTrue(rows[0].journal.orphan)
        self.assertEqual(rows[-1].title, "Sample review")
        self.assertEqual(sum(row.state.counts for row in rows), 3)

    def test_live_lock_can_only_be_replaced_by_the_local_capture(self):
        journal = self.unfinished("2026-12-05 09-00-00", phase="recording")
        with journal.lock():
            unavailable, = meetings.catalogue(self.root)
            active, = meetings.catalogue(self.root, capture=meetings.Capture(journal))
        recovered, = meetings.catalogue(self.root)
        self.assertEqual(unavailable.state.value, "unavailable")
        self.assertEqual(active.state.value, "recording")
        self.assertEqual(recovered.state.value, "recover")
