"""Durable transcription requests associated with meeting checkpoints."""

from __future__ import annotations

import datetime
import time
import uuid
from dataclasses import asdict, dataclass, replace
from pathlib import Path

from scriba.app import custom_models, jobs, meeting_folders, recovery
from scriba.app.engines import ffmpeg, vad
from scriba.app.task import Cancelled, Failure, check
from scriba.data import atomic, session
from scriba.i18n import _


def _revision(source):
    stat = source.stat()
    return stat.st_size, stat.st_mtime_ns


def _options(request, folder):
    data = asdict(request)
    for key in ("source", "out", "home"):
        path = getattr(request, key)
        if path is not None:
            path = path.resolve()
            data[key] = str(path.relative_to(folder) if path.is_relative_to(folder) else path)
    return data


def _decode(data, folder):
    fields = dict(data)
    for key in ("source", "out", "home"):
        if fields[key] is not None:
            path = Path(fields[key])
            if not path.is_absolute():
                path = (folder / path).resolve()
                if not path.is_relative_to(folder):
                    raise ValueError("the path escapes the meeting folder")
            fields[key] = path
    fields["terms"] = tuple(fields["terms"])
    fields["term_files"] = tuple(fields["term_files"])
    fields["tracks"] = tuple(ffmpeg.Track(**{
        **track, **{key: tuple(tuple(span) for span in track[key]) for key in ("muted", "named_spans", "off")}
    }) for track in fields["tracks"])
    fields["speech_filter"] = vad.Settings(**fields["speech_filter"])
    fields["audio_revision"] = tuple(fields.get("audio_revision", ()))
    if fields["custom"] is not None:
        fields["custom"] = custom_models.Custom.from_json(fields["custom"])
    return jobs.Request(**fields)


@dataclass(frozen=True)
class Transcription:
    journal: recovery.Journal
    id: str
    order: int
    revision: tuple[int, int]
    request: jobs.Request
    problem: str = ""
    published: Path | None = None

    @classmethod
    def from_checkpoint(cls, journal, data):
        stored = data.get("transcription")
        if stored is None:
            return None
        path = stored.get("published")
        identifier, order, revision = stored["id"], stored["order"], tuple(stored["revision"])
        if (not isinstance(identifier, str) or not identifier or type(order) is not int or order <= 0
                or len(revision) != 2 or any(type(value) is not int for value in revision)):
            raise ValueError("invalid transcription request")
        return cls(journal, identifier, order, revision,
                   _decode(stored["request"], journal.folder), stored.get("problem", ""),
                   (journal.folder / path).resolve() if path else None)

    @property
    def pending(self):
        return self.published is None

    @property
    def key(self):
        return "transcribe", self.id


def _find_meeting(source, root):
    scope = meeting_folders.find(source.parent)
    if scope is not None and not scope[1].external_source:
        folder = scope[0]
    elif source.parent != root and source.parent.parent == root:
        folder = source.parent
    else:
        folder = jobs.home_folder(source, root)
    folder.mkdir(parents=True, exist_ok=True)
    if folder.is_symlink():
        raise Failure(_("The saved recording could not be read."), str(folder))
    for journal in recovery.journals(folder):
        data = journal.read()
        joined = data.get("joined")
        task = Transcription.from_checkpoint(journal, data)
        if (joined and source == journal.local(joined[0])) or (task is not None and task.request.source == source):
            if data.get("phase") != "done":
                raise Failure(_("Finish the recording before transcribing it."), str(source))
            return journal
        if data.get("phase") != "done" and source.parent == journal.folder:
            raise Failure(_("Finish the recording before transcribing it."), str(source))
    if source.parent != folder and meeting_folders.read(folder) is None:
        date = datetime.datetime.now().strftime("%Y-%m-%d %H-%M-%S")
        meeting_folders.MeetingFolder(date, external_source=jobs.full_path(source)).save(folder)
    return recovery.Journal(folder, source.stem)


def enqueue(request, root, state):
    """Persist the user's exact options before the worker can acquire the job."""
    root = root.resolve()
    source = request.source.resolve()
    state.mkdir(parents=True, exist_ok=True)
    with recovery.file_lock(state / "queue-submission.lock"):
        journal = _find_meeting(source, root)
        with journal.lock():
            if not journal.path.is_file():
                journal.save("done", (), 0)
            data = journal.read()
            current = Transcription.from_checkpoint(journal, data)
            revision = _revision(source)
            if current is not None and current.pending:
                if current.revision == revision and _options(request, journal.folder) == _options(
                        current.request, journal.folder):
                    data["transcription"].pop("problem", None)
                    atomic.write_json(journal.path, data)
                    return Transcription.from_checkpoint(journal, data)
                raise Failure(_("This meeting already has a transcription queued."), str(source))
            data["transcription"] = {"id": uuid.uuid4().hex, "order": time.time_ns(), "revision": revision,
                                     "request": _options(request, journal.folder)}
            atomic.write_json(journal.path, data)
            return Transcription.from_checkpoint(journal, data)


def catalogue(root):
    if not root.is_dir():
        return []
    found = []
    for folder in root.iterdir():
        if not folder.is_dir() or folder.is_symlink() or folder.name.startswith("."):
            continue
        for journal in recovery.journals(folder):
            try:
                item = Transcription.from_checkpoint(journal, journal.read())
            except (OSError, KeyError, TypeError, ValueError):
                continue  # the recording catalogue separately reports bad recording checkpoints
            if item is not None:
                found.append(item)
    return sorted(found, key=lambda item: (item.order, item.id))


def _located(item):
    journal = item.journal
    if journal.path.is_file():
        return journal
    for path in journal.folder.parent.glob(f"*/{journal.path.name}"):
        if not path.is_symlink() and not path.parent.is_symlink():
            candidate = recovery.Journal(path.parent, journal.stem)
            if candidate.read().get("meeting_id") == journal.meeting_id:
                return candidate
    return journal


def _write(item, update):
    journal = _located(item)
    with journal.lock():
        data = journal.read()
        saved = data.get("transcription")
        if saved is None or saved.get("id") != item.id or saved.get("published"):
            return False
        update(data, saved, journal)
        atomic.write_json(journal.path, data)
        return True


def discard(item):
    return _write(item, lambda data, _saved, _journal: data.pop("transcription"))


def retry(item):
    return _write(item, lambda _data, saved, _journal: saved.pop("problem", None))


def _match(item):
    journal = _located(item)
    current = Transcription.from_checkpoint(journal, journal.read())
    if current is None or current.id != item.id:
        raise Cancelled()
    return current


def _existing(item):
    request = item.request
    output = jobs.output_folder(request.source, request.out)
    for folder in dict.fromkeys((item.journal.folder, output)):
        for path in folder.glob("*.json"):
            if path.name.startswith(".") or path.is_symlink():
                continue
            try:
                stored = session.load(path)
            except session.SessionError:
                continue
            if (stored.options.get("queue_job") == item.id
                    and stored.options.get("audio_revision") == list(item.revision)
                    and all(Path(output.path).is_file() for output in stored.outputs)):
                return path
    return None


def run(item, backend, progress, cancelled, *, removing=lambda: False):
    item = _match(item)
    try:
        check(cancelled)
        existing = item.published or _existing(item)
        if existing is not None:
            result = jobs.open_session(existing, read_only=True)[0]
        else:
            if _revision(item.request.source) != item.revision:
                raise Failure(_("The audio has changed since this transcription was queued."), str(item.request.source))
            request = replace(item.request, queue_job=item.id, audio_revision=item.revision)
            result = backend.run(request, progress, cancelled)
        path = result.session.resolve()

        def published(_data, saved, journal):
            saved["published"] = str(path.relative_to(journal.folder) if path.is_relative_to(journal.folder) else path)
            saved.pop("problem", None)

        _write(item, published)
        return result
    except Cancelled:
        if removing():
            discard(item)
        raise
    except Exception as error:  # every worker failure leaves a visible request the user can retry
        message = str(error)
        _write(item, lambda _data, saved, _journal: saved.update(problem=message))
        raise
