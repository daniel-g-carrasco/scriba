"""Persisted requests keep their order and recognise a published session."""

import tempfile
import threading
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import _setup  # noqa: F401
from fake_engines import made_result

from scriba.app import jobs, meetings, transcript_queue
from scriba.app.backend import Backend
from scriba.app.meeting_work import MeetingWork
from scriba.app.task import Cancelled, Failure, check
from scriba.core.segments import Segment
from scriba.data import session


class TranscriptQueueTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.library = self.root / "library"
        self.state = self.root / "state"

    def request(self, name):
        path = self.root / f"{name}.wav"
        path.write_bytes(b"synthetic audio")
        return jobs.Request(path, speakers=True, speaker_count=3, terms=("sample",), cpu=True)

    def publish(self, request, progress, cancelled):
        check(cancelled)
        result = made_result(request.source.parent, request.source, [Segment(0, 1, "Example")])
        raw = session.load(result.session)
        raw.options.update(queue_job=request.queue_job, audio_revision=list(request.audio_revision))
        session.save(raw, result.session)
        return result

    def test_two_requests_in_one_folder_keep_their_own_position_and_action(self):
        folder = self.library / "shared"
        folder.mkdir(parents=True)
        items = [transcript_queue.enqueue(self.request(folder / name), self.library, self.state)
                 for name in ("Zulu", "Alpha")]
        rows = meetings.catalogue(self.library, state=self.state)
        self.assertEqual([(r.position, r.transcription.id) for r in rows], [(1, items[0].id), (2, items[1].id)])
        self.assertTrue(transcript_queue.discard(rows[0].transcription))
        remaining, = meetings.catalogue(self.library, state=self.state)
        self.assertEqual(remaining.transcription.id, items[1].id)

    def test_reopening_one_folder_twice_runs_each_local_request_once(self):
        folder = self.library / "shared"
        folder.mkdir(parents=True)
        items = [transcript_queue.enqueue(self.request(folder / name), self.library, self.state)
                 for name in ("Zulu", "Alpha")]
        worker = MeetingWork(self.state)
        calls = []

        def run(request, progress, cancelled):
            calls.append(request.queue_job)
            return self.publish(request, progress, cancelled)

        for _ in range(2):
            for row in meetings.catalogue(self.library, state=self.state):
                worker.enqueue(worker.transcribe(SimpleNamespace(run=run), row.transcription, None))
        while (job := worker.take_next()) is not None:
            worker.execute(job)
            worker.finished(job)
        self.assertEqual(calls, [item.id for item in items])
        self.assertFalse(any(row.transcription.pending for row in meetings.catalogue(self.library, state=self.state)))

    def test_missing_source_and_unreadable_history_do_not_block_restart(self):
        lost, healthy = [transcript_queue.enqueue(self.request(name), self.library, self.state)
                         for name in ("Lost", "Healthy")]
        source = lost.request.source
        moved = source.rename(source.with_suffix(".away"))
        failed, ready = meetings.catalogue(self.library, state=self.state)
        self.assertTrue(failed.transcription.problem)
        self.assertEqual((ready.position, ready.transcription.id), (1, healthy.id))
        moved.rename(source)
        original = Path.iterdir

        def guarded(path):
            if path == self.root:
                raise PermissionError()
            return original(path)

        with patch.object(Path, "iterdir", guarded):
            rows = meetings.catalogue(self.library, state=self.state, previous_roots=(self.root,))
        self.assertEqual([r.position for r in rows], [1, 2])

    def test_changed_request_needs_consent_even_after_the_worker_has_taken_it(self):
        item = transcript_queue.enqueue(self.request("Transfer"), self.library, self.state)
        data = item.journal.read()
        data["transcription"]["request"] = transcript_queue._options(
            replace(item.request, out=self.root / "other"), item.journal.folder)
        from scriba.data import atomic
        atomic.write_json(item.journal.path, data)
        backend = SimpleNamespace(run=lambda *_: self.fail("unapproved request reached the engine"))
        with self.assertRaises(Cancelled):
            transcript_queue.run(item, backend, jobs.Progress(), threading.Event())
        changed, = transcript_queue.catalogue(self.library, state=self.state)
        self.assertTrue(changed.confirmation)
        self.assertIn(str(self.root / "other"), changed.review())
        self.assertIn("sample", changed.review())
        self.assertFalse(transcript_queue.retry(changed))
        self.assertTrue(transcript_queue.retry(changed, confirmed=True))
        approved, = transcript_queue.catalogue(self.library, state=self.state)
        self.assertFalse(approved.problem)
        foreign, = transcript_queue.catalogue(self.library, state=self.root / "new-profile")
        self.assertTrue(foreign.confirmation)
        item.journal.folder.rename(self.library / "moved")
        moved, = transcript_queue.catalogue(self.library, state=self.state)
        self.assertTrue(moved.confirmation)

    def test_hidden_source_is_queued_visibly_and_terms_stay_in_the_profile(self):
        folder = self.library / ".hidden"
        folder.mkdir(parents=True)
        request = replace(self.request(folder / "Memo"), terms=("PrivateMarker",))
        item = transcript_queue.enqueue(request, self.library, self.state)
        self.assertNotEqual(item.journal.folder, folder)
        restored, = transcript_queue.catalogue(self.library, state=self.state)
        self.assertEqual(restored.request.terms, request.terms)
        self.assertFalse(restored.confirmation)
        transcript_queue.run(restored, SimpleNamespace(run=self.publish), jobs.Progress(), threading.Event())
        for path in item.journal.folder.iterdir():
            if path.is_file():
                self.assertNotIn(b"PrivateMarker", path.read_bytes())

    def test_interrupted_second_request_is_restarted_before_the_third_without_duplicates(self):
        requests = [self.request(name) for name in ("First", "Second", "Third")]
        queued = [transcript_queue.enqueue(request, self.library, self.state) for request in requests]
        self.assertEqual(transcript_queue.enqueue(requests[1], self.library, self.state).id, queued[1].id)
        self.assertEqual({row.position for row in meetings.catalogue(self.library, state=self.state)}, {1, 2, 3})
        backend = SimpleNamespace(run=self.publish)
        worker = MeetingWork(self.state)
        calls, returned = [], []
        entered = threading.Event()

        def run(request, progress, cancelled):
            calls.append(request)
            if request.source == requests[1].source and not entered.is_set():
                entered.set()
                if not cancelled.wait(3):
                    raise TimeoutError("the second request was not suspended")
            result = self.publish(request, progress, cancelled)
            returned.append(request.source)
            return result

        backend.run = run
        for item in reversed(queued):
            worker.enqueue(worker.transcribe(backend, item, None))
        first = worker.take_next()
        self.assertEqual(first.transcript.id, queued[0].id)
        worker.execute(first)
        worker.finished(first)
        second = worker.take_next()
        self.assertEqual(second.transcript.id, queued[1].id)
        interruptions = []

        def working():
            try:
                worker.execute(second)
            except Cancelled as error:
                interruptions.append(error)

        thread = threading.Thread(target=working, daemon=True)
        thread.start()
        try:
            self.assertTrue(entered.wait(3))
        finally:
            worker.suspend()
            thread.join(3)
        self.assertFalse(thread.is_alive())
        self.assertEqual(len(interruptions), 1)
        prior = meetings.catalogue(self.root / "new-library", state=self.state, previous_roots=(self.library,))
        self.assertEqual({row.transcription.id for row in prior}, {queued[1].id, queued[2].id})
        restarted = MeetingWork(self.state)
        for item in transcript_queue.catalogue(self.library, state=self.state):
            if item.pending:
                restarted.enqueue(restarted.transcribe(backend, item, None))
        while (job := restarted.take_next()) is not None:
            restarted.execute(job)
            restarted.finished(job)
        self.assertEqual([req.source for req in calls],
                         [requests[0].source, requests[1].source, requests[1].source, requests[2].source])
        self.assertEqual(returned, [req.source for req in requests])
        self.assertTrue(all(req.terms == ("sample",) and req.speaker_count == 3 and req.cpu for req in calls))
        self.assertEqual(len([row for row in meetings.catalogue(self.library, state=self.state) if row.path]), 3)

    def test_restart_recognises_a_session_published_before_the_queue_update(self):
        item = transcript_queue.enqueue(self.request("Review"), self.library, self.state)
        backend = SimpleNamespace(run=self.publish)
        with patch.object(transcript_queue, "_write", side_effect=SystemExit), self.assertRaises(SystemExit):
            transcript_queue.run(item, backend, jobs.Progress(), threading.Event())
        pending, = transcript_queue.catalogue(self.library, state=self.state)
        self.assertTrue(pending.pending)
        backend.run = lambda *_: self.fail("a verified result already exists")
        result = transcript_queue.run(pending, backend, jobs.Progress(), threading.Event())
        published, = transcript_queue.catalogue(self.library, state=self.state)
        self.assertEqual(published.published, result.session)

    def test_changed_audio_is_held_with_a_reason_and_discard_keeps_the_file(self):
        request = self.request("Changed")
        item = transcript_queue.enqueue(request, self.library, self.state)
        request.source.write_bytes(b"new audio revision")
        backend = SimpleNamespace(run=lambda *_: self.fail("the source changed"))
        with self.assertRaises(Failure):
            transcript_queue.run(item, backend, jobs.Progress(), threading.Event())
        failed, = transcript_queue.catalogue(self.library, state=self.state)
        self.assertTrue(failed.problem)
        self.assertTrue(transcript_queue.discard(failed))
        self.assertEqual(request.source.read_bytes(), b"new audio revision")
        self.assertEqual(transcript_queue.catalogue(self.library, state=self.state), [])

    def test_restart_passes_the_saved_model_to_the_existing_model_validation(self):
        request = replace(self.request("Missing model"), model="unknown-example")
        item = transcript_queue.enqueue(request, self.library, self.state)
        backend = Backend(self.root / "no-models", None)
        with self.assertRaisesRegex(Failure, "Unknown model"):
            transcript_queue.run(item, backend, jobs.Progress(), threading.Event())
        failed, = transcript_queue.catalogue(self.library, state=self.state)
        self.assertIn("unknown-example", failed.problem)
        self.assertEqual(list(self.root.glob("*.json")), [])
