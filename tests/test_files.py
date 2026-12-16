#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Where a produced file goes: the first free name, never over a file that
is there (also one that appears meanwhile), whole or not at all; a set of
files moved to the revisions whole; a file of the app's own replaced."""

import errno
import functools
import os
import tempfile
import time
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest import mock

import _setup

files = _setup.shared("data.files")

REFUSALS = (errno.EPERM, errno.EXDEV, errno.ENOTSUP, errno.EOPNOTSUPP)   # what os.link answers without hard links


class PublishTest(unittest.TestCase):
    def test_failure_retry_and_competing_writer(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        dest = root / "table.csv"
        with self.assertRaises(OSError), files.publish_new(dest) as out:
            out.write("partial")
            raise OSError
        self.assertFalse(list(root.iterdir()))
        with (self.assertRaises(FileExistsError), files.publish_new(dest, b"late"),
              files.publish_new(dest, b"first")):
            pass
        published, = root.iterdir()
        self.assertTrue(published.samefile(dest))
        self.assertEqual(dest.read_bytes(), b"first")


class FreeNameTest(unittest.TestCase):
    def test_the_name_itself_then_revisions(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            self.assertEqual(files.free_name(folder, "call", ".md"), folder / "call.md")
            (folder / "call.md").write_text("x")
            self.assertEqual(files.free_name(folder, "call", "md"), folder / "call_R01.md")
            (folder / "call_R01.md").write_text("x")
            self.assertEqual(files.free_name(folder, "call", ".md").name, "call_R02.md")
            self.assertEqual(files.free_name(folder, "call", ".srt").name, "call.srt")

    def test_a_name_with_letters_outside_ascii(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = files.write_new(tmp, "riunione con Jürgen è François", ".md", "ciao")
            self.assertEqual(path.name, "riunione con Jürgen è François.md")
            self.assertEqual(files.write_new(tmp, "riunione con Jürgen è François", ".md", "x").name,
                             "riunione con Jürgen è François_R01.md")


class WriteNewTest(unittest.TestCase):
    def test_a_file_that_appears_between_the_choice_and_the_write_is_not_overwritten(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            real_link = os.link

            def someone_else_first(src, dst, *args, **kwargs):
                if Path(dst).name == "call.md":
                    Path(dst).write_text("theirs", encoding="utf-8")
                return real_link(src, dst, *args, **kwargs)
            with mock.patch.object(os, "link", someone_else_first):
                path = files.write_new(folder, "call", ".md", "mine")
            self.assertEqual(path.name, "call_R01.md")
            self.assertEqual((folder / "call.md").read_text(encoding="utf-8"), "theirs")
            self.assertEqual(path.read_text(encoding="utf-8"), "mine")
            self.assertEqual(sorted(p.name for p in folder.iterdir()), ["call.md", "call_R01.md"])

    def test_a_disk_without_hard_links_gets_the_file_by_rename(self):
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(os, "link", side_effect=OSError(1, "Operation not permitted")):
                path = files.write_new(tmp, "call", ".md", "testo\n")
            self.assertEqual(path.read_bytes(), b"testo\n")
            self.assertEqual([p.name for p in Path(tmp).iterdir()], ["call.md"])

    def test_a_write_that_fails_leaves_nothing_behind(self):
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(os, "fsync", side_effect=OSError(28, "No space left on device")), \
                    self.assertRaises(OSError):
                files.write_new(tmp, "call", ".md", "testo")
            self.assertEqual(list(Path(tmp).iterdir()), [])

    def test_the_text_is_written_as_it_is_on_every_system(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = files.write_new(tmp, "call", ".srt", "uno\ndue\n")
            self.assertEqual(path.read_bytes(), b"uno\ndue\n")


class OneNameForTheSetTest(unittest.TestCase):
    def test_the_files_of_one_transcription_share_the_first_name_free_for_all(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(files.free_stem(tmp, "call", (".md", ".srt")), "call")
            Path(tmp, "call.srt").write_text("of another day", encoding="utf-8")
            self.assertEqual(files.free_stem(tmp, "call", (".md", ".srt")), "call_R01")
            Path(tmp, "call_R01.md").write_text("x", encoding="utf-8")
            self.assertEqual(files.free_stem(tmp, "call", ("md", "srt")), "call_R02")


class ClaimTest(unittest.TestCase):
    def test_a_file_a_program_wrote_takes_a_free_name_and_the_temporary_is_gone(self):
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "call.mkv").write_bytes(b"the user's")
            made = files.temporary_name(tmp, ".mkv")
            made.write_bytes(b"video")
            path = files.claim(made, tmp, "call", ".mkv")
            self.assertEqual((path.name, path.read_bytes()), ("call_R01.mkv", b"video"))
            self.assertEqual(sorted(p.name for p in Path(tmp).iterdir()), ["call.mkv", "call_R01.mkv"])
            self.assertEqual(Path(tmp, "call.mkv").read_bytes(), b"the user's")


@contextmanager
def taken_at_the_last_instant(name: Path):
    """Another program makes `name` right before this one takes it, after every look that it is free."""
    def late(real, path_at):
        def call(*args, **kwargs):
            if Path(args[path_at]) == name and not os.path.lexists(name):
                name.write_text("theirs", encoding="utf-8")
            return real(*args, **kwargs)
        return call
    with mock.patch.object(os, "rename", late(os.rename, 1)), mock.patch.object(os, "replace", late(os.replace, 1)), \
            mock.patch.object(os, "open", late(os.open, 0)):
        yield


def without_hard_links(test):
    """The test once for each answer of a disk that refuses hard links, in a folder of its own."""
    @functools.wraps(test)
    def run(self):
        for code in REFUSALS:
            with self.subTest(errno.errorcode[code]), tempfile.TemporaryDirectory() as tmp, \
                    mock.patch.object(os, "link", side_effect=OSError(code, os.strerror(code))):
                test(self, Path(tmp))
    return run


class NoHardLinksTest(unittest.TestCase):
    """A disk that refuses hard links (FAT and exFAT, some shares, the documents portal of a Flatpak): the file is
    published all the same, whole, and never over a file that is there."""

    @without_hard_links
    def test_a_revision_is_published(self, folder):
        (folder / "plan_R03.json").write_bytes(b"three")
        path = files.write_revision(folder / "plan_R03.json", b"four")
        self.assertEqual((path.name, path.read_bytes()), ("plan_R04.json", b"four"))
        self.assertEqual((folder / "plan_R03.json").read_bytes(), b"three")
        self.assertEqual(sorted(p.name for p in folder.iterdir()), ["plan_R03.json", "plan_R04.json"])

    @without_hard_links
    def test_a_file_a_program_wrote_takes_a_free_name(self, folder):
        (folder / "call.mkv").write_bytes(b"the user's")
        made = files.temporary_name(folder, ".mkv")
        made.write_bytes(b"video")
        path = files.claim(made, folder, "call", ".mkv")
        self.assertEqual((path.name, path.read_bytes()), ("call_R01.mkv", b"video"))
        self.assertEqual((folder / "call.mkv").read_bytes(), b"the user's")
        self.assertEqual(sorted(p.name for p in folder.iterdir()), ["call.mkv", "call_R01.mkv"])

    @without_hard_links
    def test_a_move_takes_a_free_name_and_no_other(self, folder):
        (folder / "a.md").write_text("mine", encoding="utf-8")
        (folder / "b.md").write_text("theirs", encoding="utf-8")
        with self.assertRaises(FileExistsError):
            files.move_new(folder / "a.md", folder / "b.md")
        self.assertEqual((folder / "b.md").read_text(encoding="utf-8"), "theirs")
        files.move_new(folder / "a.md", folder / "c.md")
        self.assertEqual((folder / "c.md").read_text(encoding="utf-8"), "mine")
        self.assertEqual(sorted(p.name for p in folder.iterdir()), ["b.md", "c.md"])

    @without_hard_links
    def test_a_file_that_appears_at_the_last_instant_is_not_replaced(self, folder):
        with taken_at_the_last_instant(folder / "call.md"):
            path = files.write_new(folder, "call", ".md", "mine")
        self.assertEqual((path.name, path.read_text(encoding="utf-8")), ("call_R01.md", "mine"))
        self.assertEqual((folder / "call.md").read_text(encoding="utf-8"), "theirs")
        with taken_at_the_last_instant(folder / "call_R02.md"):
            path = files.write_revision(folder / "call_R01.md", b"mine too")
        self.assertEqual((path.name, path.read_bytes()), ("call_R03.md", b"mine too"))
        self.assertEqual((folder / "call_R02.md").read_text(encoding="utf-8"), "theirs")
        with taken_at_the_last_instant(folder / "moved.md"), self.assertRaises(FileExistsError):
            files.move_new(path, folder / "moved.md")
        self.assertEqual((folder / "moved.md").read_text(encoding="utf-8"), "theirs")
        self.assertEqual(path.read_bytes(), b"mine too")
        self.assertEqual(sorted(p.name for p in folder.iterdir()),
                         ["call.md", "call_R01.md", "call_R02.md", "call_R03.md", "moved.md"])

    @without_hard_links
    def test_a_rename_that_fails_leaves_no_file_under_the_name(self, folder):
        (folder / "plan.json").write_bytes(b"zero")
        held = PermissionError(13, "held")
        with mock.patch.object(os, "rename", side_effect=held), mock.patch.object(os, "replace", side_effect=held), \
                self.assertRaises(PermissionError):
            files.write_revision(folder / "plan.json", b"one")
        self.assertEqual([p.name for p in folder.iterdir()], ["plan.json"])


class RevisionsTest(unittest.TestCase):
    def test_a_move_never_goes_over_a_file_that_is_there(self):
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "a.md").write_text("mine", encoding="utf-8")
            Path(tmp, "b.md").write_text("theirs", encoding="utf-8")
            with self.assertRaises(FileExistsError):
                files.move_new(Path(tmp, "a.md"), Path(tmp, "b.md"))
            self.assertEqual(Path(tmp, "b.md").read_text(encoding="utf-8"), "theirs")
            files.move_new(Path(tmp, "a.md"), Path(tmp, "c.md"))
            self.assertEqual(sorted(p.name for p in Path(tmp).iterdir()), ["b.md", "c.md"])

    def test_a_set_goes_to_the_revisions_under_one_number(self):
        with tempfile.TemporaryDirectory() as tmp:
            for name in ("call.md", "call.srt", "call_notes.md"):
                Path(tmp, name).write_text(name, encoding="utf-8")
            Path(tmp, "old").mkdir()
            Path(tmp, "old", "call_R01.srt").write_text("before", encoding="utf-8")
            moved = files.to_revisions(tmp, "call", ("", "_notes"), (".md", ".srt"), "old")
            # R01 is taken by one of them: the whole set takes R02
            self.assertEqual(sorted(p.name for p in moved), ["call_R02.md", "call_R02.srt", "call_R02_notes.md"])
            self.assertEqual(sorted(p.name for p in Path(tmp).iterdir()), ["old"])
            self.assertEqual(Path(tmp, "old", "call_R01.srt").read_text(encoding="utf-8"), "before")
            self.assertEqual(files.to_revisions(tmp, "call", ("",), (".md",), "old"), [])

    def test_a_set_that_cannot_be_moved_whole_is_put_back(self):
        with tempfile.TemporaryDirectory() as tmp:
            for name in ("call.md", "call.srt"):
                Path(tmp, name).write_text(name, encoding="utf-8")
            real = files.move_new

            def second_locked(source, dest):
                if str(source).endswith(".srt"):
                    raise PermissionError(13, "open in another program")
                return real(source, dest)
            with mock.patch.object(files, "move_new", second_locked), self.assertRaises(OSError):
                files.to_revisions(tmp, "call", ("",), (".md", ".srt"), "old")
            self.assertEqual(sorted(p.name for p in Path(tmp).iterdir()), ["call.md", "call.srt", "old"])
            self.assertEqual(list(Path(tmp, "old").iterdir()), [])


class ReplaceTest(unittest.TestCase):
    def test_a_file_of_the_apps_own_is_replaced_whole_even_when_windows_holds_it_for_an_instant(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp, "session.json")
            path.write_text("old", encoding="utf-8")
            real, refusals = os.replace, [PermissionError(13, "held")]

            def held_at_first(src, dst):
                if refusals:
                    raise refusals.pop()
                return real(src, dst)
            with mock.patch.object(os, "replace", side_effect=held_at_first), mock.patch.object(time, "sleep"):
                files.replace(path, "new\n")
            self.assertEqual(path.read_bytes(), b"new\n")
            self.assertEqual([p.name for p in Path(tmp).iterdir()], ["session.json"])


if __name__ == "__main__":
    unittest.main()
