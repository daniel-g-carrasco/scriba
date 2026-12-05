import datetime
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import _setup  # noqa: F401
from scriba.app import jobs, meeting_folders
from scriba.core.segments import Segment
from scriba.data import markdown, session


class MeetingTitleTest(unittest.TestCase):
    def test_a_locked_folder_keeps_every_file_and_reopening_retries_the_move(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        folder = root / "2026-11-19 10-17-48"
        folder.mkdir()
        source = folder / f"{folder.name} recording.mka"
        source.write_bytes(b"original recording")
        subtitles = folder / f"{source.stem}_transcript.srt"
        subtitles.write_text("1\n00:00:00,000 --> 00:00:01,000\nHello\n", encoding="utf-8")
        saved = folder / f"{subtitles.stem}.json"
        session.save(session.Session(source=str(source), outputs=[session.Output("srt", str(subtitles))]), saved)
        meeting_folders.MeetingFolder(folder.name).save(folder)
        before = {p.name: p.read_bytes() for p in (source, subtitles, saved)}
        result, _request = jobs.open_session(saved)
        with patch.object(meeting_folders, "rename_directory", side_effect=PermissionError("open file")):
            self.assertEqual(jobs.save_meeting_title(result, "Plan"), "Plan")
        self.assertEqual(result.folder, folder)
        self.assertIn("Scriba will try again", result.notes[-1])
        self.assertEqual({name: (folder / name).read_bytes() for name in before}, before)
        opened, request = jobs.open_session(saved)
        target = root / f"{folder.name} Plan"
        self.assertEqual(opened.folder, target)
        self.assertEqual(opened.meeting_title, "Plan")
        self.assertEqual(request.source, target / source.name)
        self.assertEqual(Path(opened.outputs[0].path), target / subtitles.name)
        self.assertEqual(opened.segments[0].text, "Hello")
        self.assertEqual({name: (target / name).read_bytes() for name in before}, before)
        self.assertFalse(folder.exists())
        jobs.save_meeting_title(opened, "PLAN")
        self.assertEqual(opened.folder.name, f"{folder.name} PLAN")
        self.assertEqual([p.name for p in root.iterdir()], [opened.folder.name])
        self.assertEqual(jobs.open_session(opened.session)[0].meeting_title, "PLAN")

    def test_the_calls_own_title_comes_first_and_is_safe_for_an_export(self):
        named = (("Ada Example", 0, 30),)
        title = jobs.suggest_meeting_title("Piano / montaggio", named, "Ada Example")
        self.assertEqual(title, "Piano / montaggio")
        self.assertEqual(jobs.titled_stem(title, Path("2026-11-19 10-17-48 registrazione.mka"),
                                         datetime.datetime(2026, 11, 20)), "2026-11-19 10-17-48 Piano montaggio")

    def test_otherwise_the_others_read_in_the_call_without_the_user(self):
        def title(*speakers, peer="", me="Io"):
            named = tuple((name, start, start + seconds) for start, (name, seconds) in enumerate(speakers))
            return jobs.suggest_meeting_title("", named, peer, me)
        self.assertEqual(title(("Ada Example - Fictional Studio", 20)), "Call with Ada Example")
        self.assertEqual(title(peer="Vela Example - Fictional Studio"), "Call with Vela Example")
        self.assertEqual(title(("Ada Example", 5), ("Cora Example", 40)), "Call with Cora Example and Ada Example")
        self.assertEqual(title(("Ada Example", 30), ("Cora Example", 20), ("Timo Example", 10)),
                         "Call with Ada Example, Cora Example and Timo Example")
        # Meet does not mark the user's tile: the user's name is left out through Scriba's name for the microphone
        self.assertEqual(title(("Ada Example", 9), ("Dana Example - Fictional Studio", 50), me="Dana Example"),
                         "Call with Ada Example")
        five = [(f"{name} Example", 50 - n) for n, name in enumerate(("Ada", "Cora", "Timo", "Vela", "Nilo"))]
        self.assertEqual(title(*five), "Call with Ada Example, Cora Example and 3 others")

    def test_with_nobody_read_there_is_no_title_and_what_was_said_never_is(self):
        self.assertEqual(jobs.suggest_meeting_title("", (), "", "Io"), "")
        self.assertEqual(jobs.suggest_meeting_title("   ", (("Io", 0, 30),), "", "Io"), "")

    def test_editing_a_title_updates_the_session_and_the_transcript_keeps_its_base(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            source = folder / "2026-11-19 10-17-48 registrazione.mka"
            meeting = folder / "before.json"
            session.save(session.Session(source=str(source)), meeting)
            existing = folder / "before.md"
            existing.write_text("previous transcript", encoding="utf-8")
            result = jobs.Result([], meeting, [Segment(0, 5, "hello", "Speaker 1")], 1, 5, "cpu", {},
                                 source=source, folder=folder, stem="before",
                                 header=markdown.Header(source=str(source), duration=5,
                                                        when=datetime.datetime(2026, 11, 20)))
            self.assertEqual(jobs.save_meeting_title(result, " Piano / portico "), "Piano / portico")
            saved = jobs.save_names(result, {"Speaker 1": "Ada"})
            self.assertIn("Ada", existing.read_text(encoding="utf-8"))
            self.assertEqual(session.load(meeting).extra["meeting_title"], "Piano / portico")
            self.assertTrue(all(Path(o.path).stem == "before" for o in saved.outputs))
