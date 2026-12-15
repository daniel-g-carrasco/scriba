"""One background operation per profile, independently of audio capture."""

from __future__ import annotations

import shutil
import threading
import time
from collections.abc import Callable, Hashable
from dataclasses import dataclass, field
from pathlib import Path

from scriba import WINDOWS
from scriba.app import finishing, jobs, recovery, transcript_queue
from scriba.app import recording as audio
from scriba.app.engines import ffmpeg
from scriba.app.paths import nearest_folder
from scriba.app.task import Failure, check
from scriba.core import recording
from scriba.i18n import _


@dataclass(eq=False)
class Work:
    key: Hashable
    run: Callable
    done: Callable
    cancel: threading.Event = field(default_factory=threading.Event)
    journal: recovery.Journal | None = None
    estimate: finishing.Estimate | None = None
    postpone: bool = False
    order: int = field(default_factory=time.time_ns)
    transcript: transcript_queue.Transcription | None = None
    progress: jobs.Progress | None = None
    discard: bool = False


class MeetingWork:
    """Reserve work on the caller's event loop and run it outside that loop."""

    def __init__(self, state: Path):
        self.lock_path = state / "meeting-work.lock"
        self.waiting: list[Work] = []
        self.active: Work | None = None
        self.recorder = None
        self.capture_reserve: tuple[Path, int] | None = None
        self.capture_changing = False

    @property
    def busy(self):
        return self.active is not None or bool(self.waiting)

    def enqueue(self, job):
        if self.has(job.key):
            return False
        self.waiting.append(job)
        return True

    def has(self, key):
        return self.get(key) is not None

    def get(self, key):
        return next((job for job in (self.active, *self.waiting) if job is not None and job.key == key), None)

    def take_next(self, *, blocked=False):
        if blocked or self.capture_changing or self.active is not None or not self.waiting:
            return None
        self.active = min(self.waiting, key=lambda job: job.order)
        self.waiting.remove(self.active)
        return self.active

    def execute(self, job):
        self.lock_path.parent.mkdir(parents=True, exist_ok=True)
        with recovery.file_lock(self.lock_path):
            try:
                if job.transcript is None:
                    check(job.cancel)
                return job.run()
            finally:
                if job.postpone:
                    job.journal.postpone()

    def finished(self, job):
        if self.active is job:
            self.active = None

    def suspend(self):
        if self.active is not None:
            self.active.cancel.set()

    def postpone(self, job):
        if self.active is job:
            job.postpone = True
            job.cancel.set()
            return False
        return self.remove(job)

    def remove(self, job):
        if job not in self.waiting:
            return False
        self.waiting.remove(job)
        return True

    def begin_capture(self, root, tracks):
        self.capture_changing = True
        self.capture_reserve = (root, tracks)

    @staticmethod
    def open_capture(backend, monitor, plan, root, now, stem, cfg, location):
        monitor.stop()
        location.append(audio.meeting_folder(root, now))
        recorder = backend.recorder(plan, location[0], stem)
        recorder.follow_call = WINDOWS and cfg.follow_call_mute
        recorder.teams_names = WINDOWS and cfg.teams_names
        recorder.call_stop_minutes = min(60, max(0, cfg.call_stop_minutes)) if WINDOWS else None
        recorder.start()
        return recorder

    def opened_capture(self, recorder):
        self.recorder = recorder
        self.capture_changing = False
        if recorder is None:
            self.capture_reserve = None

    def close_capture(self, recorder):
        takes = recorder.stop()
        journal = getattr(recorder, "journal", None)
        if journal is not None and journal.read().get("phase") != "finishing:closing":
            raise Failure(_("The saved recording could not be read."), str(journal.path))
        return takes, recorder.snapshot()

    def released_capture(self):
        self.recorder = None
        self.capture_reserve = None
        self.capture_changing = False

    def check_space(self, folder, required):
        free = shutil.disk_usage(folder).free - required
        reserve = self.capture_reserve
        capture_disk = Path(nearest_folder(str(reserve[0] / ".scriba-space-check"))) if reserve is not None else None
        if capture_disk is not None and folder.stat().st_dev == capture_disk.stat().st_dev:
            enough = recording.may_start(free, reserve[1])
        else:
            enough = free >= 0
        if not enough:
            raise Failure(_("There is not enough room to finish this recording."), str(folder))

    def finish_recording(self, backend, journal, folder, stem, elapsed, roles, done, *, takes=None):
        estimate = finishing.Estimate(getattr(backend, "speeds_file", None), elapsed, len(roles), roles.count("me"))
        if journal is not None and journal.proposal is not None and (
                selection := journal.proposal.selection()) is not None:
            estimate.use_excerpt(selection[1] - selection[0])
        cancel = threading.Event()
        key = ("finish", journal.meeting_id if journal is not None else folder)

        def phase(step):
            estimate.step(step)
            # Allow for four full-size buffers at the recorder's PCM rate,
            # including the intermediates used for echo removal and the mix.
            if step in (audio.JOINING, audio.TRIMMING, audio.CLEANING, audio.MIXING):
                location = journal.folder if journal is not None else folder
                self.check_space(location, int(elapsed * max(1, len(roles)) * 48000 * 4 * 4))

        def run():
            if journal is not None:
                journal.resumable = True
            with ffmpeg.background_recording_threads():
                if takes is None:
                    finished = backend.recover(journal, cancel, phase, fraction=estimate.report, offer_cut=True)
                else:
                    finished = backend.finish(takes, folder, stem, cancel, phase, elapsed=elapsed,
                                              fraction=estimate.report, journal=journal, offer_cut=True)
            if not cancel.is_set() and not finished.pending:
                estimate.complete()
            return finished

        order = journal.finish_order if journal is not None else 0
        return Work(key, run, done, cancel, journal, estimate, order=order or time.time_ns())

    @staticmethod
    def transcribe(backend, item, done):
        progress = jobs.Progress()
        cancel = threading.Event()

        def run():
            return transcript_queue.run(item, backend, progress, cancel, removing=lambda: job.discard)

        job = Work(item.key, run, done, cancel, order=item.order, transcript=item, progress=progress)
        return job
