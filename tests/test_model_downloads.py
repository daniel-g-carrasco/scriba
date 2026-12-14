"""One application queue owns downloads, including pause and orderly shutdown."""

import queue
import tempfile
import threading
import unittest
from pathlib import Path

import _setup  # noqa: F401 - adds the source checkout to sys.path

from scriba.app import models
from scriba.app.config import Config
from scriba.app.model_downloads import DownloadState, ModelDownloads, Shown, shown
from scriba.app.task import Cancelled, check


def _setup_spin(condition, flush, timeout=3.0):
    """Until `condition` holds, the observers' callbacks run meanwhile."""
    import time
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        flush()
        if condition():
            return True
        time.sleep(0.01)
    return condition()


class Backend:
    def __init__(self, folder):
        self.models_dir = Path(folder)
        self.available = set()
        self.calls = []
        self.entered = threading.Event()
        self.finish = threading.Event()
        self.cancelled = threading.Event()
        self.release_cancel = threading.Event()
        self.hold = False
        self.hold_cancel = False
        self.failure = None
        self.network_error_on_cancel = False

    def has(self, model):
        return model.key in self.available

    def download(self, model, progress, cancelled):
        self.calls.append(model.key)
        progress.phase("checking")
        progress(3, model.size)
        self.entered.set()
        if self.hold:
            cancelled.wait(2)
            if cancelled.is_set():
                self.cancelled.set()
                if self.hold_cancel:
                    self.release_cancel.wait(2)
                if self.network_error_on_cancel:
                    raise OSError("connection closed after pause")
                raise Cancelled()
            self.finish.wait(2)
        check(cancelled)
        if self.failure:
            raise self.failure
        progress.phase("verifying")
        self.available.add(model.key)
        return self.models_dir / model.filename


class DownloadTest(unittest.TestCase):
    def setUp(self):
        self.tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.backend = Backend(self.tmp)
        self.cfg = Config()
        self.saved = []
        self.callbacks = queue.Queue()
        self.downloads = ModelDownloads(self.backend, self.cfg, lambda: self.saved.append(True),
                                        dispatch=self.callbacks.put)
        self.addCleanup(self.clean)

    def clean(self):
        self.backend.release_cancel.set()
        self.backend.finish.set()
        self.downloads.shutdown()
        self.assertTrue(self.downloads.wait(3))

    def flush(self):
        while not self.callbacks.empty():
            self.callbacks.get_nowait()()

    def test_only_missing_required_models_are_started_automatically(self):
        self.backend.available.add(models.SILERO_VAD.key)
        self.downloads.start_required()
        self.assertTrue(self.downloads.wait(3))
        self.assertEqual(self.backend.calls, [models.WHISPER_TURBO.key, models.WESPEAKER.key,
                                              *(m.key for m in models.community_set({}).models)])
        self.assertEqual(self.downloads.state.phase, "ready")

    def test_upgrade_from_015_downloads_only_the_new_community_set(self):
        self.backend.available.update((models.WHISPER_TURBO.key, models.SILERO_VAD.key, models.WESPEAKER.key))
        self.downloads.start_required()
        self.assertTrue(self.downloads.wait(3))
        self.assertEqual(self.backend.calls, [m.key for m in models.community_set({}).models])
        self.assertEqual(self.downloads.state.phase, "ready")

    def test_optional_model_is_never_started_without_an_explicit_request(self):
        self.downloads.start_required()
        self.assertTrue(self.downloads.wait(3))
        self.assertNotIn(models.WHISPER_LARGE.key, self.backend.calls)
        self.downloads.download(models.WHISPER_LARGE)
        self.assertTrue(self.downloads.wait(3))
        self.assertIn(models.WHISPER_LARGE.key, self.backend.calls)

    def test_repeated_requests_do_not_start_a_second_worker(self):
        self.backend.hold = True
        self.downloads.start_required()
        self.assertTrue(self.backend.entered.wait(1))
        self.downloads.start_required()
        self.downloads.download(models.WHISPER_TURBO)
        self.assertEqual(self.backend.calls, [models.WHISPER_TURBO.key])
        self.assertTrue(self.downloads.busy)

    def test_a_model_taken_out_while_queued_is_never_downloaded(self):
        self.backend.hold = True
        self.downloads.download(models.WHISPER_TURBO)
        self.assertTrue(self.backend.entered.wait(1))
        self.downloads.download(models.WHISPER_LARGE)
        stopped = self.downloads.forget(models.WHISPER_LARGE.key)
        self.assertTrue(stopped.is_set())                    # nothing of it was being written
        self.assertEqual(self.downloads.queued_keys, (models.WHISPER_TURBO.key,))
        self.assertEqual(self.downloads.state.total, models.WHISPER_TURBO.size)
        self.backend.finish.set()
        self.assertTrue(self.downloads.wait(3))
        self.assertEqual(self.backend.calls, [models.WHISPER_TURBO.key])

    def test_the_transfer_of_a_model_taken_out_stops_and_the_queue_goes_on(self):
        self.backend.hold = True
        self.downloads.download(models.WHISPER_LARGE)
        self.assertTrue(self.backend.entered.wait(1))
        self.downloads.download(models.SILERO_VAD)
        self.backend.hold = False                            # the next one runs through; this one is held already
        stopped = self.downloads.forget(models.WHISPER_LARGE.key)
        self.assertTrue(stopped.wait(3))
        self.assertTrue(self.backend.cancelled.is_set())
        self.assertTrue(self.downloads.wait(3))
        self.assertEqual(self.backend.calls, [models.WHISPER_LARGE.key, models.SILERO_VAD.key])
        self.assertNotIn(models.WHISPER_LARGE.key, self.backend.available)
        self.assertEqual(self.downloads.state.phase, "ready")
        self.assertFalse(self.cfg.models_download_paused)    # taking a model out is no pause

    def test_a_model_taken_out_as_its_download_ends_never_takes_the_next_one_with_it(self):
        # the second review: A taken out between the check after its download
        # and its leaving the queue; B, next, came out without being downloaded
        self.backend.hold = True
        self.downloads.download(models.WHISPER_LARGE)
        self.assertTrue(self.backend.entered.wait(1))
        self.downloads.download(models.SILERO_VAD)
        original, events, removers = self.downloads._stopped, [], []

        def stopped(model):
            result = original(model)
            if model is models.WHISPER_LARGE and not removers:
                # the user takes A out from another thread at this very moment
                remover = threading.Thread(target=lambda: events.append(self.downloads.forget(model.key)))
                removers.append(remover)
                remover.start()
                remover.join(0.3)
            return result
        self.downloads._stopped = stopped
        self.backend.hold = False
        self.backend.finish.set()
        self.assertTrue(self.downloads.wait(3))
        self.assertEqual(self.backend.calls, [models.WHISPER_LARGE.key, models.SILERO_VAD.key])
        self.assertIn(models.SILERO_VAD.key, self.backend.available)
        removers[0].join(2)
        self.assertTrue(events[0].wait(1))
        self.assertEqual((self.downloads.queued_keys, self.downloads.state.phase), ((), "ready"))

    def test_a_model_never_started_is_stopped_at_once_even_when_it_is_first_in_the_queue(self):
        # the third review: A taken out while it downloads, then B, next in
        # the queue, before A had stopped: B never ran, its event stayed off
        self.backend.hold, self.backend.hold_cancel = True, True
        self.downloads.download(models.WHISPER_LARGE)
        self.assertTrue(self.backend.entered.wait(1))
        self.downloads.download(models.SILERO_VAD)
        first = self.downloads.forget(models.WHISPER_LARGE.key)
        self.assertTrue(self.backend.cancelled.wait(2))         # A is stopping, not stopped yet
        second = self.downloads.forget(models.SILERO_VAD.key)
        self.assertTrue(second.is_set())                         # B was never written: at once
        self.assertFalse(first.is_set())
        self.backend.release_cancel.set()
        self.assertTrue(first.wait(3))
        self.assertTrue(self.downloads.wait(3))
        self.assertEqual(self.backend.calls, [models.WHISPER_LARGE.key])

    def test_pause_keeps_the_partial_file_and_persists_the_choice(self):
        partial = self.backend.models_dir / (models.WHISPER_TURBO.filename + ".part")
        partial.write_bytes(b"partial data")
        self.backend.hold = True
        self.backend.network_error_on_cancel = True
        self.downloads.start_required()
        self.assertTrue(self.backend.entered.wait(1))
        self.downloads.pause()
        self.assertTrue(self.downloads.wait(3))
        self.assertEqual(partial.read_bytes(), b"partial data")
        self.assertTrue(self.cfg.models_download_paused)
        self.assertTrue(self.saved)
        self.assertEqual(self.downloads.state.phase, "paused")

    def test_a_persisted_pause_prevents_automatic_network_work(self):
        self.cfg.models_download_paused = True
        self.downloads.start_required()
        self.assertFalse(self.downloads.busy)
        self.assertEqual(self.backend.calls, [])
        self.assertEqual(self.downloads.state.phase, "paused")

    def test_a_pause_from_a_previous_run_shows_what_its_parts_hold(self):
        part = self.backend.models_dir / (models.WHISPER_TURBO.filename + models.PART_SUFFIX)
        part.write_bytes(b"x" * 1000)
        self.cfg.models_download_paused = True
        self.downloads.start_required()
        self.assertEqual((self.downloads.state.phase, self.downloads.state.done), ("paused", 1000))
        self.assertGreater(shown(self.downloads.state, self.downloads.busy).fraction, 0)

    def test_resume_after_pause_reuses_the_queue(self):
        self.cfg.models_download_paused = True
        self.downloads.start_required()
        self.downloads.resume()
        self.assertTrue(self.downloads.wait(3))
        self.assertFalse(self.cfg.models_download_paused)
        self.assertEqual(len(self.backend.calls), len(self.downloads.required))

    def test_immediate_resume_waits_for_the_old_writer_to_finish(self):
        self.backend.hold = self.backend.hold_cancel = True
        self.downloads.start_required()
        self.assertTrue(self.backend.entered.wait(1))
        self.downloads.pause()
        self.assertTrue(self.backend.cancelled.wait(1))
        self.downloads.resume()
        self.assertEqual(len(self.backend.calls), 1)
        self.backend.hold = False
        self.backend.release_cancel.set()
        self.assertTrue(self.downloads.wait(3))
        self.assertEqual(self.backend.calls.count(models.WHISPER_TURBO.key), 2)

    def test_shutdown_remains_busy_until_cancellation_has_finished(self):
        self.backend.hold = self.backend.hold_cancel = True
        self.downloads.start_required()
        self.assertTrue(self.backend.entered.wait(1))
        self.downloads.shutdown()
        self.assertTrue(self.backend.cancelled.wait(1))
        self.assertTrue(self.downloads.busy)
        self.assertEqual(self.downloads.state.phase, "stopping")
        self.assertFalse(self.cfg.models_download_paused)
        self.backend.release_cancel.set()
        self.assertTrue(self.downloads.wait(3))
        self.downloads.resume()
        self.assertEqual(len(self.backend.calls), 1)

    def test_errors_are_recoverable_and_not_automatically_retried(self):
        self.backend.failure = OSError("no room")
        self.downloads.start_required()
        self.assertTrue(self.downloads.wait(3))
        self.assertEqual(self.downloads.state.phase, "error")
        self.assertIn("no room", self.downloads.state.error)
        self.downloads.start_required()
        self.assertEqual(len(self.backend.calls), 1)
        self.backend.failure = None
        self.downloads.resume()
        self.assertTrue(self.downloads.wait(3))
        self.assertEqual(self.downloads.state.phase, "ready")

    def failed_first(self):
        """The first model of two failed: the queue stands, said in error."""
        self.backend.hold = True
        self.downloads.download(models.WHISPER_LARGE)
        self.assertTrue(self.backend.entered.wait(1))
        self.downloads.download(models.SILERO_VAD)
        self.backend.hold, self.backend.failure = False, OSError("no room")
        self.backend.finish.set()
        self.assertTrue(self.downloads.wait(3))
        self.assertEqual((self.downloads.state.phase, self.downloads.state.model_key),
                         ("error", models.WHISPER_LARGE.key))
        self.backend.failure = None

    def test_taking_out_the_model_that_failed_lets_the_queue_go_on(self):
        # the fourth review: Silero waited for ever, the state still in error
        self.failed_first()
        self.downloads.forget(models.WHISPER_LARGE.key)
        self.assertTrue(_setup_spin(lambda: self.downloads.state.phase == "ready", self.flush))
        self.assertEqual(self.backend.calls, [models.WHISPER_LARGE.key, models.SILERO_VAD.key])
        self.assertEqual(self.downloads.state.error, "")

    def test_taking_out_the_model_that_failed_keeps_the_user_s_pause(self):
        self.failed_first()
        self.cfg.models_download_paused = True
        self.downloads.forget(models.WHISPER_LARGE.key)
        self.assertEqual((self.downloads.state.phase, self.downloads.queued_keys),
                         ("paused", (models.SILERO_VAD.key,)))
        self.assertEqual(self.backend.calls, [models.WHISPER_LARGE.key])

    def test_taking_out_the_last_model_that_failed_says_the_queue_is_empty(self):
        self.backend.failure = OSError("no room")
        self.downloads.download(models.WHISPER_LARGE)
        self.assertTrue(self.downloads.wait(3))
        self.downloads.forget(models.WHISPER_LARGE.key)
        self.assertEqual((self.downloads.state.phase, self.downloads.state.error, self.downloads.queued_keys),
                         ("ready", "", ()))

    def test_a_model_taken_out_while_its_failure_is_being_said_lets_the_queue_go_on(self):
        # the fifth review: taken out after the failure and before the queue
        # says it, the worker still alive; Silero waited for ever and the
        # event that lets the first model's files go never came
        from unittest import mock

        from scriba.app import model_downloads
        self.backend.failure = OSError("no room")
        events, alive = [], []

        def complain(_where, _error):
            alive.append(threading.current_thread().is_alive() and self.downloads.busy)
            self.backend.failure = None
            events.append(self.downloads.forget(models.WHISPER_LARGE.key))
        with mock.patch.object(model_downloads, "complain", complain):
            self.downloads.download(models.WHISPER_LARGE)
            self.downloads.download(models.SILERO_VAD)
            self.assertTrue(_setup_spin(lambda: self.downloads.state.phase == "ready", self.flush))
        self.assertEqual(alive, [True])
        self.assertTrue(events[0].wait(1))
        self.assertEqual(self.backend.calls, [models.WHISPER_LARGE.key, models.SILERO_VAD.key])
        self.assertEqual((self.downloads.state.error, self.downloads.queued_keys), ("", ()))

    def test_observers_are_dispatched_and_can_unsubscribe_without_stopping_work(self):
        seen = []
        unsubscribe = self.downloads.subscribe(seen.append)
        self.downloads.start_required()
        self.assertTrue(self.downloads.wait(3))
        self.assertEqual(seen, [])
        self.flush()
        self.assertEqual(seen[-1].phase, "ready")
        unsubscribe()
        self.downloads.download(models.WHISPER_LARGE)
        self.assertTrue(self.downloads.wait(3))
        count = len(seen)
        self.flush()
        self.assertEqual(len(seen), count)

    def test_phase_and_partial_byte_progress_belong_to_the_current_model(self):
        self.backend.hold = True
        self.downloads.start_required()
        self.assertTrue(self.backend.entered.wait(1))
        self.assertEqual(self.downloads.state.model_key, models.WHISPER_TURBO.key)
        self.assertEqual(self.downloads.state.done, 3)
        self.assertEqual(self.downloads.state.total, sum(m.size for m in self.downloads.required))

    def test_new_settings_roundtrip_and_old_settings_receive_defaults(self):
        cfg = Config.from_json({"version": 1, "theme": "dark"})
        self.assertFalse(cfg.models_download_paused)
        self.assertTrue(cfg.keep_running)
        cfg.models_download_paused = True
        cfg.keep_running = False
        copy = Config.from_json(cfg.to_json())
        self.assertTrue(copy.models_download_paused)
        self.assertFalse(copy.keep_running)

class ShownTest(unittest.TestCase):
    """The bar of the models page (gui/models_page.py), without GTK."""

    def test_ready_shows_no_empty_bar(self):
        self.assertEqual(shown(DownloadState("ready", 0, 0), busy=False), Shown(False, 0.0, True))

    def test_a_transfer_going_shows_its_point(self):
        self.assertEqual(shown(DownloadState("downloading", 25, 100), busy=True), Shown(True, 0.25, False))
        self.assertEqual(shown(DownloadState("connecting", 0, 0), busy=True), Shown(True, 0.0, False))

    def test_paused_and_failed_keep_the_point_reached(self):
        self.assertEqual(shown(DownloadState("paused", 40, 100), busy=False), Shown(True, 0.4, False))
        self.assertEqual(shown(DownloadState("error", 75, 100, error="cut"), busy=False), Shown(True, 0.75, False))

    def test_nothing_asked_yet_shows_nothing(self):
        self.assertEqual(shown(DownloadState("idle"), busy=False), Shown(False, 0.0, False))

