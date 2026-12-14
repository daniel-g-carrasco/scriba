"""The files of the folder of the models (app/models.py): which ones no
model of this version uses any more, and the one deletion there, which
never leaves the folder; Precise taken out through the queue
(app/model_downloads.py, remove). On made-up folders."""

import os
import queue
import tempfile
import threading
import unittest
from pathlib import Path

import _setup  # noqa: F401

from scriba.app import custom_models, models
from scriba.app.backend import needed_models
from scriba.app.config import Config
from scriba.app.model_downloads import ModelDownloads
from scriba.app.task import Cancelled


def touch(folder: Path, *names: str, size: int = 4) -> None:
    for name in names:
        (folder / name).write_bytes(b"x" * size)


# the folder as a user of this version has it, Precise downloaded, a voices'
# set ready and a download of the set going (its lock)
IN_USE = (*(model.filename for model in models.CATALOGUE), models.community_set().marker, models.SET_LOCK,
          models.WHISPER_LARGE.filename + models.PART_SUFFIX)


class UnusedFilesTest(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory())) / "models"
        self.folder.mkdir()

    def test_a_folder_of_this_version_has_nothing_unused(self):
        touch(self.folder, *IN_USE)
        self.assertEqual(models.unused_files(self.folder), [])

    def test_older_models_parts_and_markers_are_listed_with_their_size(self):
        touch(self.folder, *IN_USE)
        touch(self.folder, "ggml-large-v2.bin", size=10)
        touch(self.folder, "ggml-medium.bin.part", "community-1-r00-plda.npz", "community-1-r00.active.json")
        self.assertEqual(models.unused_files(self.folder), [
            ("community-1-r00-plda.npz", 4), ("community-1-r00.active.json", 4), ("ggml-large-v2.bin", 10),
            ("ggml-medium.bin.part", 4)])

    def test_no_file_in_use_is_ever_among_the_unused(self):
        touch(self.folder, *IN_USE, "old.bin")
        unused = {name for name, _size in models.unused_files(self.folder)}
        self.assertEqual(unused & set(IN_USE), set())
        self.assertEqual(unused, {"old.bin"})

    def test_the_users_own_models_and_their_parts_are_in_use(self):
        sha = "b" * 64
        custom = custom_models.Custom(custom_models.identifier(sha), "whisper-it",
                                      str(self.folder / f"{custom_models.identifier(sha)}-m.bin"), sha, 4,
                                      "https://huggingface.co/owner/whisper-it/resolve/" + "c" * 40 + "/m.bin")
        touch(self.folder, Path(custom.path).name, Path(custom.path).name + models.PART_SUFFIX, "custom-old-m.bin")
        used = custom_models.names_in([custom.to_json()], self.folder)
        self.assertEqual(models.unused_files(self.folder, used), [("custom-old-m.bin", 4)])

    def test_folders_and_links_are_never_listed(self):
        (self.folder / "cache").mkdir()
        outside = self.folder.parent / "mine.bin"
        outside.write_bytes(b"mine")
        try:
            os.symlink(outside, self.folder / "link.bin")
        except (OSError, NotImplementedError):
            pass        # no links here: the folder alone is tried
        self.assertEqual(models.unused_files(self.folder), [])

    def test_a_folder_not_made_yet_has_nothing(self):
        self.assertEqual(models.unused_files(self.folder / "not-yet"), [])


class DeleteTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.folder = self.tmp / "models"
        self.folder.mkdir()

    def test_only_the_files_asked_for_go(self):
        touch(self.folder, "a.bin", "a.bin.part", "b.bin")
        models.delete(self.folder, ("a.bin", "a.bin.part", "never-there.bin"))
        self.assertEqual(sorted(p.name for p in self.folder.iterdir()), ["b.bin"])

    def test_nothing_outside_the_folder_is_ever_deleted(self):
        mine = self.tmp / "mine.bin"
        mine.write_bytes(b"mine")
        (self.folder / "sub").mkdir()
        touch(self.folder, "a.bin")
        for names in (["../mine.bin"], [str(mine)], ["sub"], ["a.bin", "sub/x.bin"], [".."]):
            with self.subTest(names=names), self.assertRaises(ValueError):
                models.delete(self.folder, names)
        self.assertTrue(mine.is_file() and (self.folder / "a.bin").is_file())   # a refusal deletes nothing

    def test_a_link_is_not_followed_nor_deleted(self):
        mine = self.tmp / "mine.bin"
        mine.write_bytes(b"mine")
        try:
            os.symlink(mine, self.folder / "link.bin")
        except (OSError, NotImplementedError) as e:
            self.skipTest(f"no symbolic links here: {e}")
        with self.assertRaises(ValueError):
            models.delete(self.folder, ["link.bin"])
        self.assertTrue(mine.is_file() and (self.folder / "link.bin").is_symlink())

    def test_the_files_wait_for_the_transfer_to_stop(self):
        touch(self.folder, "a.bin")
        stopped = threading.Event()
        done = threading.Event()
        threading.Thread(target=lambda: (models.delete(self.folder, ["a.bin"], stopped), done.set())).start()
        self.assertFalse(done.wait(0.2))
        self.assertTrue((self.folder / "a.bin").is_file())
        stopped.set()
        self.assertTrue(done.wait(3))
        self.assertFalse((self.folder / "a.bin").exists())

    def test_only_what_is_still_unused_goes(self):
        touch(self.folder, "old.bin", "older.bin")
        listed = [name for name, _size in models.unused_files(self.folder)]
        # meanwhile "old.bin" became a model of the user's
        models.delete_unused(self.folder, listed, used={"old.bin"})
        self.assertEqual(sorted(p.name for p in self.folder.iterdir()), ["old.bin"])


class Backend:
    def __init__(self, folder):
        self.models_dir = Path(folder)

    def has(self, model):
        return False

    def download(self, model, progress, cancelled):
        cancelled.wait(3)           # a transfer that goes until it is stopped
        raise Cancelled()


class RemoveTest(unittest.TestCase):
    def setUp(self):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.cfg = Config()
        self.saved = []
        self.downloads = ModelDownloads(Backend(folder), self.cfg, lambda: self.saved.append(True),
                                        dispatch=queue.Queue().put)
        self.addCleanup(self.downloads.shutdown)

    def test_only_precise_is_optional(self):
        self.assertEqual(self.downloads.optional, (models.WHISPER_LARGE,))

    def test_a_model_the_transcription_needs_is_never_removed(self):
        for model in needed_models():
            with self.subTest(model=model.key), self.assertRaises(ValueError):
                self.downloads.remove(model)

    def test_precise_leaves_the_queue_its_transfer_stops_and_fast_takes_its_place(self):
        self.downloads.download(models.WHISPER_LARGE)
        self.cfg.quality = "large"
        stopped = self.downloads.remove(models.WHISPER_LARGE)
        self.assertTrue(stopped.wait(3))
        self.assertNotIn(models.WHISPER_LARGE.key, self.downloads.queued_keys)
        self.assertEqual(self.cfg.quality, "turbo")
        self.assertTrue(self.saved)

    def test_another_quality_chosen_stays(self):
        self.cfg.quality = "custom-aaaaaaaaaaaa"
        self.downloads.remove(models.WHISPER_LARGE)
        self.assertEqual(self.cfg.quality, "custom-aaaaaaaaaaaa")


if __name__ == "__main__":
    unittest.main()
