import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import _setup  # noqa: F401
from fake_engines import made_result
from scriba.app import meetings, process
from scriba.app.engines import ffmpeg
from scriba.app.task import Failure
from scriba.core.segments import Segment
from scriba.data import session


class LimitsTest(unittest.TestCase):
    def test_large_candidates_do_not_hide_a_valid_meeting(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        result = made_result(folder, folder / "test.wav", [Segment(0, 1, "Example")])
        path = result.session
        size = path.stat().st_size
        session.load(path, limit=size)
        with self.assertRaises(session.SessionError):
            session.load(path, limit=size - 1)
        (folder / "large.json").write_bytes(b" " * (size + 1))
        with patch.object(session, "INDEX_BYTES", size):
            self.assertEqual(meetings.in_folder(folder).path, path)

    def test_probe_rejects_excess_output_even_after_valid_json(self):
        line = '{"format":{"duration":"60"},"streams":[{"codec_type":"audio"}]}'

        def run(*args, on_stdout, **kwargs):
            on_stdout(line)
            return process.Run(0, [])

        with patch.object(ffmpeg, "_need", return_value="ffprobe"), patch.object(process, "run", run):
            with patch.object(ffmpeg, "PROBE_BYTES", len(line) + 1):
                self.assertEqual(ffmpeg.probe("example").duration, 60)
            with patch.object(ffmpeg, "PROBE_BYTES", len(line)), self.assertRaises(Failure):
                ffmpeg.probe("example")
