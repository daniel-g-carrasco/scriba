"""What a recording read in its call, as the Transcribe page says it
(app/call_people.py): from the tags of made-up recordings, through the
same reading of ffprobe's answer the app does (engines/ffmpeg.parse_probe)."""

import json
import tempfile
import unittest
from pathlib import Path

import _setup  # noqa: F401

from scriba.app import call_people, recording, recovery
from scriba.app.engines import ffmpeg
from scriba.core import naming


def media(people=0, source="", named=(), peer=""):
    """A recording of Scriba's as ffprobe describes it: the call's tags on
    the file, the names read on the computer's sound track."""
    tags = {}
    if people:
        tags[ffmpeg.TEAMS_PEOPLE_TAG] = str(people)
    if source:
        tags[ffmpeg.CALL_SOURCE_TAG] = source
    if peer:
        tags[ffmpeg.TEAMS_PEER_TAG] = peer
    others = {ffmpeg.ROLE_TAG: "others"}
    if named:
        from scriba.core import spans
        others[ffmpeg.NAMED_TAG] = spans.write_spans(named)
    return ffmpeg.parse_probe(json.dumps({
        "format": {"duration": "3600", "tags": tags},
        "streams": [{"codec_type": "audio", "tags": {ffmpeg.ROLE_TAG: "me"}},
                    {"codec_type": "audio", "tags": others}]}))


NAMED = (("Ada Example", 10.0, 70.0), ("Cora Example - Fictional Studio", 80.0, 100.0),
         ("Ida Example", 120.0, 125.0), ("Ada Example", 130.0, 140.0))


class ReadTest(unittest.TestCase):
    def test_a_teams_call_gives_its_people_and_the_others_names(self):
        found = call_people.read(media(4, naming.TEAMS, NAMED))
        self.assertEqual(found, call_people.Read(naming.TEAMS, 4, ("Ada Example", "Cora Example", "Ida Example")))
        title, subtitle = call_people.said(found)
        self.assertEqual(title, "Detected in the Teams call")
        self.assertEqual(subtitle.splitlines(), [
            "4 people, you included · Ada Example, Cora Example and Ida Example",
            "After the transcription the names are proposed for the voices."])

    def test_people_detected_and_voices_requested_are_distinct(self):
        found = call_people.Read(people=16)
        for choice, expected in ((None, "12"), (1, "1"), (12, "12"), (0, "counts the voices")):
            count = call_people.proposed_count(choice, found, 0, 12)
            text = call_people.said(found, count)[1]
            self.assertIn("16 people", text)
            self.assertIn(expected, text.splitlines()[1])
        self.assertIn("off", call_people.said(found, 12, voices=False)[1])

    def test_a_file_without_the_calls_tags_reads_nothing(self):
        self.assertIsNone(call_people.read(media()))
        plain = ffmpeg.parse_probe(json.dumps({"format": {"duration": "60"}, "streams": [{"codec_type": "audio"}]}))
        self.assertIsNone(call_people.read(plain))

    def test_the_users_own_name_is_never_among_the_names(self):
        named = (("Vela Example - Fictional Studio", 0.0, 50.0), *NAMED)
        found = call_people.read(media(5, naming.MEET, named), me="Vela Example")
        self.assertEqual(found.names, ("Ada Example", "Cora Example", "Ida Example"))
        self.assertNotIn("Vela", call_people.said(found)[1])

    def test_many_names_are_cut_with_how_many_more(self):
        named = tuple((f"Person {n:02d} Example", float(n), n + 60.0 - n) for n in range(1, 13))
        found = call_people.read(media(14, naming.MEET, named))
        self.assertEqual(len(found.names), 12)
        title, subtitle = call_people.said(found)
        self.assertEqual(title, "Detected in the Google Meet call")
        names = subtitle.splitlines()[0].split(" · ")[1]
        self.assertEqual(names.count("Example"), call_people.NAMED_IN_ROW - 1)
        self.assertTrue(names.endswith("and 8 others"), names)

    def test_an_older_recording_says_only_the_call(self):
        found = call_people.read(media(3))
        self.assertEqual(found, call_people.Read("", 3, ()))
        self.assertEqual(call_people.said(found), ("Detected in the call", "3 people, you included"))

    def test_an_unknown_source_is_not_taken_for_a_program(self):
        self.assertEqual(call_people.read(media(3, "zoom")).source, "")

    def test_names_without_a_count_promise_only_the_names(self):
        found = call_people.read(media(0, naming.TEAMS, peer="Vela Example - Fictional Studio"))
        self.assertEqual(found, call_people.Read(naming.TEAMS, 0, ("Vela Example",)))
        self.assertEqual(call_people.said(found)[1],
                         "Vela Example\nAfter the transcription the names are proposed for the voices.")


class CountTest(unittest.TestCase):
    def test_the_users_number_then_the_calls_then_the_settings(self):
        found = call_people.Read(naming.TEAMS, 6, ())
        self.assertEqual(call_people.proposed_count(3, found, 2, 12), 3)
        self.assertEqual(call_people.proposed_count(0, found, 2, 12), 0)       # automatic, chosen for this file
        self.assertEqual(call_people.proposed_count(None, found, 2, 12), 6)
        self.assertEqual(call_people.proposed_count(None, None, 2, 12), 2)
        self.assertEqual(call_people.proposed_count(None, call_people.Read(names=("Ada",)), 0, 12), 0)

    def test_the_number_stays_within_the_rows_range(self):
        self.assertEqual(call_people.proposed_count(None, call_people.Read(naming.MEET, 30, ()), 0, 12), 12)


class SourceTagTest(unittest.TestCase):
    def test_the_source_survives_the_checkpoint_and_the_joined_files_tags(self):
        with tempfile.TemporaryDirectory() as folder:
            journal = recovery.Journal(Path(folder), "invented")
            take = recording.Take("out", "others", "Headset", Path(folder) / "invented.flac", teams_people=4,
                                  call_source=naming.MEET)
            journal.save("recording", [take], 1)
            restored, = journal.takes()
            self.assertEqual(restored.call_source, naming.MEET)
            args = recording.join_arguments("ffmpeg", [restored], "invented.mka")
            tags = dict(arg.split("=", 1) for arg in args if arg.startswith("SCRIBA_") and "=" in arg)
            self.assertEqual(ffmpeg.parse_probe(json.dumps({"format": {"tags": tags}})).call_source, naming.MEET)

    def test_a_checkpoint_of_an_older_version_has_no_source(self):
        with tempfile.TemporaryDirectory() as folder:
            journal = recovery.Journal(Path(folder), "invented")
            journal.save("recording", [recording.Take("out", "others", "Headset", Path(folder) / "a.flac")], 1)
            data = json.loads(journal.path.read_text(encoding="utf-8"))
            for take in data["takes"]:
                take.pop("call_source")
            journal.path.write_text(json.dumps(data), encoding="utf-8")
            restored, = journal.takes()
            self.assertEqual(restored.call_source, "")
            self.assertNotIn(ffmpeg.CALL_SOURCE_TAG, " ".join(recording.join_arguments("ffmpeg", [restored], "a.mka")))

    def test_the_recorder_tells_meet_from_teams(self):
        from test_recorder import gstreamer

        from scriba.app.teams import Reading
        from scriba.core import devices

        for browser, source in (("", naming.TEAMS), ("chrome", naming.MEET)):
            with tempfile.TemporaryDirectory() as folder:
                plan = devices.Plan(None, (devices.Device("out", "Headset", devices.OUTPUT),))
                recorder = gstreamer().Recorder(plan, Path(folder), "invented")
                recorder._state = "recording"
                recorder.teams_names = True
                recorder.teams_reading(Reading("ready", ("Ada Example",), 3, browser=browser))
                self.assertEqual(recorder._call_source, source)


if __name__ == "__main__":
    unittest.main()
