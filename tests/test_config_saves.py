import tempfile
import unittest
from pathlib import Path

import _setup  # noqa: F401
from scriba.app import config


class SaveTest(unittest.TestCase):
    def test_suspended_io_preserves_later_edits_including_an_undo(self):
        path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "settings.json"
        cfg = config.load(path)
        dispatched = []
        saves = config.Saves(lambda work, done: dispatched.append((work, done)), self.fail)
        initial = cfg.my_name
        cfg.my_name = "Example"
        saves.submit(cfg, path)
        cfg.my_name = initial
        cfg.remember_queue_root(path.parent)
        saves.submit(cfg, path)
        self.assertEqual(len(dispatched), 1)
        while dispatched:
            work, done = dispatched.pop()
            done(work(), None)
        restored = config.load(path)
        self.assertEqual(restored.my_name, initial)
        self.assertEqual(restored.queue_roots, [str(path.parent)])
