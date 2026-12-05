#!/usr/bin/env python3
"""The meetings list skips the folder of previous revisions in every interface language."""

import tempfile
import unittest
from pathlib import Path
from unittest import mock

import _setup  # noqa: F401

from scriba.app import interface_languages, meetings
from scriba.data import session


class RevisionsFolderTest(unittest.TestCase):
    def test_a_revisions_folder_named_in_another_interface_language_is_not_a_meeting(self):
        text = session.dumps(session.Session(source="call.mka", duration=60.0))
        names = {"Previous revisions", "Revisioni precedenti", "Revisiones anteriores"}
        with tempfile.TemporaryDirectory() as root:
            meeting = Path(root)
            for folder in ("Revisiones anteriores", "Another call"):
                (meeting / folder).mkdir()
                (meeting / folder / "call_transcript.json").write_text(text, encoding="utf-8")
            (meeting / "call_transcript.json").write_text(text, encoding="utf-8")
            with mock.patch.object(interface_languages, "translations", return_value=names):
                found = meetings._sessions(meeting, nested=True)
            self.assertEqual(sorted(path.relative_to(meeting).as_posix() for path in found),
                             ["Another call/call_transcript.json", "call_transcript.json"])


if __name__ == "__main__":
    unittest.main()
