"""The one models page does not own transfers or prevent recording."""

import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

import _setup

Gtk, Adw = _setup.gtk_or_skip()

import fake_engines  # noqa: E402
from test_window import TestApp  # noqa: E402

from scriba.app import models  # noqa: E402
from scriba.gui.preferences import PreferencesDialog  # noqa: E402
from scriba.gui.sizing import preference_size  # noqa: E402


class ModelsInterfaceTest(unittest.TestCase):
    def setUp(self):
        self.tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.engines = fake_engines.FakeBackend(Path(self.tmp))
        self.app = TestApp(self.tmp, self.engines)
        self.app.cfg.measured_device = "cpu"
        self.window = self.app._window()
        self.window.result.muted = True
        self.addCleanup(self.close)

    def close(self):
        self.app.downloads.shutdown()
        self.assertTrue(_setup.spin(lambda: not self.app.downloads.busy))
        self.window.destroy()

    def test_a_model_of_the_user_s_is_added_chosen_renamed_and_removed_from_the_page(self):
        from scriba.app import custom_models
        path = Path(self.tmp) / "whisper-it.bin"
        path.write_bytes(fake_engines.ggml_model())
        self.window.show_models()
        page = self.window.models
        page._add_file(str(path))
        self.assertTrue(_setup.spin(lambda: self.app.cfg.custom_models))
        custom = custom_models.entries(self.app.cfg.custom_models)[0]
        self.assertEqual((custom.name, self.app.cfg.quality), ("whisper-it", custom.id))
        self.assertTrue(_setup.spin(lambda: custom.id in page.custom_looks))
        self.assertIn("80 mel", page.custom_rows[custom.id].get_subtitle())
        self.assertNotIn(custom.id, page.custom_icons)              # usable: no warning before its name
        self.window.transcribe._load_choices()                    # as when a recording is open
        self.assertEqual(self.window.transcribe._qualities[-1], custom.id)
        self.assertEqual(self.window.transcribe.quality_row.get_selected(), 2)
        page._rename_custom(custom.id, "  Whisper   italiano ")
        self.assertEqual(page.custom_rows[custom.id].get_title(), "Whisper italiano")
        self.confirm_removal(page, custom)
        self.assertEqual((self.app.cfg.custom_models, self.app.cfg.quality), ([], "turbo"))
        self.assertNotIn(custom.id, page.custom_rows)
        self.assertTrue(path.is_file())                             # a file of the user's is never deleted

    def test_the_window_never_looks_at_the_models_files_itself_while_downloads_go(self):
        # a share that does not answer would stop the window (second review)
        from scriba.app import custom_models
        path = Path(self.tmp) / "whisper-it.bin"
        path.write_bytes(fake_engines.ggml_model())
        custom_models.add(self.app.cfg, custom_models.from_file(path))
        main, looked = threading.get_ident(), []
        original = custom_models.present

        def present(custom):
            looked.append(threading.get_ident())
            return original(custom)
        with mock.patch.object(custom_models, "present", present):
            self.window.show_models()
            page = self.window.models
            page._show_custom()                                     # the list as the settings have it now
            row = next(iter(page.custom_rows.values()))
            self.assertTrue(_setup.spin(lambda: "80 mel" in row.get_subtitle()))
            for _ in range(20):                                     # as many updates as a download sends
                page.refresh()
        self.assertTrue(looked)
        self.assertNotIn(main, looked)

    def confirm_removal(self, page, custom):
        """The removal asked and confirmed in its dialog, as the user does."""
        shown = []
        with mock.patch.object(Adw.AlertDialog, "present", lambda dialog, _parent: shown.append(dialog)):
            page._confirm_removal(custom)
        self.assertEqual(len(shown), 1)
        shown[0].emit("response", "remove")

    def test_a_model_removed_while_it_downloads_leaves_the_queue_and_its_file_goes(self):
        from scriba.app import custom_models
        from scriba.app.task import check
        held, entered, original = threading.Event(), threading.Event(), self.engines.download
        self.addCleanup(held.set)
        part = Path(self.tmp) / "models" / "custom-aaaaaaaaaaaa-ggml-model.bin.part"

        def download(model, progress, cancelled):
            if model.key == custom_models.identifier("a" * 64):
                part.parent.mkdir(parents=True, exist_ok=True)
                part.write_bytes(b"half")
                entered.set()
                while not held.wait(0.02):
                    check(cancelled)                            # stops at the next chunk, as models.download
            return original(model, progress, cancelled)
        sha = "a" * 64
        custom = custom_models.Custom(custom_models.identifier(sha), "whisper-it", str(part)[:-len(".part")], sha,
                                      1_000_000, f"https://huggingface.co/owner/whisper-it/resolve/{'c' * 40}/m.bin")
        other = custom_models.Custom(custom_models.identifier("b" * 64), "other", str(part.with_name("o.bin")),
                                     "b" * 64, 1_000_000, custom.url)
        for made in (custom, other):
            custom_models.add(self.app.cfg, made)
        self.engines._missing = [custom.as_model(), other.as_model()]
        self.window.show_models()
        page = self.window.models
        with mock.patch.object(self.engines, "download", side_effect=download):
            self.app.downloads.download(custom.as_model())
            self.app.downloads.download(other.as_model())
            self.assertTrue(entered.wait(2))
            self.assertEqual(self.app.downloads.queued_keys, (custom.id, other.id))
            self.confirm_removal(page, custom)
            self.assertEqual(self.app.downloads.queued_keys, (other.id,))
            self.assertTrue(_setup.spin(lambda: not part.exists()))        # deleted once the transfer stopped
            self.assertTrue(_setup.spin(lambda: not self.app.downloads.busy))
        self.assertEqual([c.id for c in custom_models.entries(self.app.cfg.custom_models)], [other.id])
        self.assertNotEqual(self.app.downloads.state.phase, "error")

    def test_a_file_that_is_no_model_is_refused_with_its_reason_and_nothing_is_kept(self):
        path = Path(self.tmp) / "model.safetensors"
        path.write_bytes(b"PK\x03\x04" + b"\0" * 100)
        self.window.show_models()
        toasts = []
        with mock.patch.object(self.window, "toast", side_effect=toasts.append):
            self.window.models._add_file(str(path))
            self.assertTrue(_setup.spin(lambda: len(toasts) > 1))
        self.assertIn("convert", toasts[-1])
        self.assertEqual(self.app.cfg.custom_models, [])

    def test_automatic_missing_models_leave_record_available_and_share_one_page(self):
        self.engines._missing = list(self.app.downloads.required)
        self.assertEqual(self.window.views.get_visible_child_name(), "record")
        self.assertTrue(_setup.spin(lambda: not self.engines.missing()))
        self.window.show_models()
        page = self.window.nav.get_visible_page()
        self.assertEqual(page.get_tag(), "models")
        self.window.nav.pop()
        self.window.show_models()
        self.assertIs(self.window.nav.get_visible_page(), page)
        self.assertNotIn(models.WHISPER_LARGE, self.app.downloads.required)

    def test_closing_preferences_does_not_cancel_the_application_download(self):
        entered, released = threading.Event(), threading.Event()
        original = self.engines.download

        def download(model, progress, cancelled):
            entered.set()
            released.wait(3)
            self.assertFalse(cancelled.is_set())
            return original(model, progress, cancelled)
        self.addCleanup(released.set)
        with mock.patch.object(self.engines, "download", side_effect=download):
            self.engines._missing = [models.WHISPER_TURBO]
            self.app.downloads.start_required()
            self.assertTrue(entered.wait(1))
            dialog = PreferencesDialog(self.window, self.app)
            dialog.present(self.window)
            dialog.close()
            self.assertTrue(self.app.downloads.busy)
            released.set()
            self.assertTrue(_setup.spin(lambda: not self.app.downloads.busy))
        self.assertFalse(hasattr(dialog, "_download"))
        self.assertFalse(hasattr(dialog, "precise_button"))

    def test_the_download_bar_keeps_its_space_from_the_buttons_under_it(self):
        from scriba.gui.style_values import SPACE_L
        held, original = threading.Event(), self.engines.download
        self.addCleanup(held.set)

        def download(model, progress, cancelled):
            progress(model.size * 0.4, model.size)
            held.wait(3)
            return original(model, progress, cancelled)
        with mock.patch.object(self.engines, "download", side_effect=download):
            self.engines._missing = [models.WHISPER_TURBO]
            self.app.downloads.start_required()
            self.window.present()                       # laid out: the space is measured, not assumed
            self.window.show_models()
            page = self.window.nav.get_visible_page()
            self.assertTrue(_setup.spin(lambda: page.cancel_button.get_visible()
                                        and page.cancel_button.get_height() > 0 and page.progress.get_height() > 0))
            _ok, bar = page.progress.compute_bounds(page)
            _ok, button = page.cancel_button.compute_bounds(page)
            self.assertGreaterEqual(button.get_y() - (bar.get_y() + bar.get_height()), SPACE_L)
            held.set()

    def test_file_choices_stay_accessible_while_required_models_are_missing(self):
        self.engines._missing = list(self.app.downloads.required)
        self.app.cfg.models_download_paused = True
        source = Path(self.tmp) / "recording.wav"
        source.write_bytes(b"fixture")
        self.window.transcribe.open(str(source))
        self.assertTrue(_setup.spin(lambda: self.window.transcribe.media is not None))
        self.assertEqual(self.window.transcribe.stack.get_visible_child_name(), "setup")
        self.assertFalse(self.window.transcribe.start_button.get_sensitive())
        self.window.transcribe.start()
        self.assertFalse(self.window.transcribe.busy)
        self.assertEqual(self.window.nav.get_visible_page().get_tag(), "models")

    def test_precise_quality_stays_visible_and_never_silently_falls_back_to_fast(self):
        source = Path(self.tmp) / "recording.wav"
        source.write_bytes(b"fixture")
        page = self.window.transcribe
        page.open(str(source))
        self.assertTrue(_setup.spin(lambda: page.media is not None))
        self.assertTrue(page.quality_row.get_visible())
        page.quality_row.set_selected(1)
        self.assertEqual(self.app.cfg.quality, "large")
        self.assertFalse(page.start_button.get_sensitive())
        page.start()
        self.assertFalse(page.busy)
        self.assertFalse(self.engines.precise)
        self.window.models.download_precise()
        self.assertTrue(_setup.spin(lambda: self.engines.precise))
        self.assertTrue(_setup.spin(lambda: page.start_button.get_sensitive()))
        self.assertEqual(page.request().model, "large")

    def test_graphics_card_test_cannot_start_during_recording(self):
        self.app.cfg.measured_device = ""
        with mock.patch.object(type(self.window.record), "busy", new_callable=mock.PropertyMock, return_value=True):
            self.assertFalse(self.window.cards.start())
            dialog = PreferencesDialog(self.window, self.app)
            dialog._test_again()
            self.assertIsNone(self.window.cards.running)
        self.assertEqual(self.engines.tests, 0)

    def test_preferences_size_has_no_minimum_larger_than_the_available_workarea(self):
        self.assertEqual(preference_size(600, 640, 400, 300), (400, 300))
        self.assertEqual(preference_size(600, 640, 1200, 900), (600, 640))
        with mock.patch("scriba.gui.preferences.available_size", return_value=(400, 300)):
            dialog = PreferencesDialog(self.window, self.app)
            dialog.present(self.window)
            self.assertTrue(_setup.spin(lambda: dialog.get_root() is not None))
            from scriba import WINDOWS
            if WINDOWS:
                self.assertLessEqual(dialog.get_content_width(), 400)
                self.assertLessEqual(dialog.get_content_height(), 300)
            root = dialog.get_root()
            if isinstance(root, Gtk.Window) and root is not self.window:
                self.assertTrue(root.get_resizable())
                width, height = root.get_default_size()
                self.assertLessEqual(width, 400)
                self.assertLessEqual(height, 300)
                self.assertTrue(_setup.spin(lambda: root.get_mapped() and root.get_width() > 0))
                root.set_default_size(380, 250)
                from gi.repository import Gdk
                layout = Gdk.ToplevelLayout.new()
                layout.set_resizable(root.get_resizable())
                Gdk.Toplevel.present(root.get_surface(), layout)
                self.assertTrue(_setup.spin(lambda: 0 < root.get_width() <= 380 and 0 < root.get_height() <= 250))
