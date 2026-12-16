"""The library uses the same private profile as the application's update project."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import _setup  # noqa: F401
from scriba.app import services, updates


class CleanupTest(unittest.TestCase):
    def test_only_the_finished_registered_file_is_removed(self):
        cache = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict("os.environ", {"XDG_CACHE_HOME": str(cache),
                                                     "XDG_CONFIG_HOME": str(cache / "config")}))
        project = services.project()
        expected = services.app_paths().cache_folder / "installers"
        paths = []
        self.addCleanup(updates.release_held)
        for version in ("1.0", "1.1", "1.2"):
            folder = updates.download_folder(project)
            self.assertEqual(folder.parent, expected)
            path = folder / project.installer_name(version)
            path.write_bytes(b"fixture")
            paths.append(path)
        for path in paths[1:]:
            updates._remember(project, path)
        updates.clean_downloads(project)
        self.assertTrue(all(path.exists() for path in paths))
        updates.release_held()
        paths[2].write_bytes(b"another file")
        updates.clean_downloads(project)
        self.assertEqual([p.exists() for p in paths], [True, False, True])
