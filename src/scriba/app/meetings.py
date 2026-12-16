"""The meeting library, shared by the window and the command-line commands."""

from __future__ import annotations

import datetime
import re
from contextlib import ExitStack
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING

from scriba import APP_NAME
from scriba.app import config, interface_languages, jobs, meeting_folders, recovery, transcript_queue
from scriba.app.engines import ffmpeg
from scriba.app.log import complain
from scriba.app.task import Failure
from scriba.core import meeting_state, speakers, timeline
from scriba.data import edits, session
from scriba.i18n import _

if TYPE_CHECKING:
    from scriba.app.meeting_work import Work

DATE_FORMAT = "%Y-%m-%d %H-%M-%S"
DATE_PATTERN = re.compile(meeting_folders.DATE)


def default_folder(cfg: config.Config) -> Path:
    if cfg.recordings_folder:
        return Path(cfg.recordings_folder)
    try:
        from gi.repository import GLib

        music = GLib.get_user_special_dir(GLib.UserDirectory.DIRECTORY_MUSIC)
    except ImportError:
        music = None
    return (Path(music) if music else Path.home() / "Music") / APP_NAME


def _dated(text: str) -> datetime.datetime | None:
    if date := DATE_PATTERN.match(text):
        try:
            return datetime.datetime.strptime(date[0], DATE_FORMAT)
        except ValueError:
            pass
    return None


@dataclass(frozen=True)
class Meeting:
    folder: Path
    source: Path | None
    path: Path | None
    date: datetime.datetime
    title: str
    duration: float
    journal: recovery.Journal | None = None
    capture: Capture | None = None
    work: Work | None = None
    queued: bool = False
    transcription: transcript_queue.Transcription | None = None
    position: int = 0

    @property
    def identity(self):
        if self.transcription:
            return self.folder, self.transcription.id
        if self.journal:
            return self.folder, self.journal.meeting_id
        return self.folder, self.path or self.source

    @property
    def state(self) -> meeting_state.State:
        audio_work = self.work is not None and self.work.estimate is not None
        pending = self.transcription is not None and self.transcription.pending
        return meeting_state.describe(
            recording=self.capture is not None, finishing=self.capture is not None and self.capture.finishing,
            refining=audio_work and not self.queued, finish_queued=audio_work and self.queued,
            choice=bool(self.journal and self.journal.proposal),
            recoverable=self.journal is not None, unavailable=bool(self.journal and self.journal.problem),
            transcribed=self.path is not None,
            transcription_queued=pending, transcription_failed=pending and bool(self.transcription.problem),
            transcribing=pending and self.work is not None and not self.queued and not audio_work)

    def open(self) -> jobs.Result:
        if self.path is None:
            raise Failure(_("This meeting has no transcript."), jobs.full_path(self.folder))
        return jobs.open_session(self.path, read_only=True)[0]

    def summary(self, result: jobs.Result | None = None) -> dict:
        title = (result.meeting_title or self.title) if result is not None else self.title
        return {"date": self.date.isoformat(timespec="seconds"), "title": title, "duration": self.duration,
                "transcribed": self.path is not None, "voices": result.speakers if result else 0,
                "names": dict(result.names) if result else {}, "path": jobs.full_path(self.folder)}


@dataclass(frozen=True)
class Capture:
    journal: recovery.Journal
    finishing: bool = False


def _meeting(folder: Path, path: Path | None, source: Path | None = None, *, probe=True, fallback=None) -> Meeting:
    stored = session.load(path) if path is not None else None
    state = meeting_folders.read(folder)
    when = _dated(folder.name) or (_dated(source.stem) if source else None)
    if when is None and stored and stored.created:
        try:
            when = datetime.datetime.fromisoformat(stored.created).replace(tzinfo=None)
        except ValueError:
            pass
    if when is None:
        when = fallback or datetime.datetime.fromtimestamp((source or path or folder).stat().st_mtime)
    title = state.title if state and state.target else stored.extra.get("meeting_title", "") if stored else ""
    if not isinstance(title, str) or not title:
        title = folder.name[len(when.strftime(DATE_FORMAT)):].strip() if _dated(folder.name) else folder.name
    duration = stored.duration if stored else 0.0
    if stored is None and source and probe:
        try:
            media = ffmpeg.probe(source)
            duration = media.duration
            title = media.meeting_title or title
        except Failure:
            pass
    return Meeting(folder, source, path, when, title, duration)


def _sessions(folder: Path, nested: bool) -> list[Path]:
    subfolders = [folder]
    if nested:
        revisions = interface_languages.translations("Previous revisions")
        subfolders.extend(p for p in folder.iterdir() if p.is_dir() and not p.is_symlink()
                          and not p.name.startswith(".") and p.name not in revisions)
    found = []
    for subfolder in subfolders:
        for path in subfolder.glob("*.json"):
            if path.name.startswith(".") or path.is_symlink():
                continue
            try:
                session.load(path, limit=session.INDEX_BYTES)
            except session.SessionError:
                continue
            found.append(path)
    return sorted(found, key=lambda p: (p.stat().st_mtime_ns, p.name), reverse=True)


def in_folder(folder: Path, source: Path | None = None, *, probe=True) -> Meeting | None:
    folder = folder.resolve()
    possible = _sessions(folder, nested=True)
    recordings = sorted(p for p in folder.glob("*.mka") if p.is_file() and not p.is_symlink())
    if source is not None:
        possible = [path for path in possible if Path(session.load(path).source).resolve() == source
                    or Path(session.load(path).source).name == source.name]
    path = possible[0] if possible else None
    if source is None and recordings:
        preferred = Path(session.load(path).source).name if path is not None else ""
        source = next((p for p in recordings if p.name == preferred), recordings[0])
    return _meeting(folder, path, source, probe=probe) if path is not None or source is not None else None


def list_meetings(root: Path, *, probe=True) -> list[Meeting]:
    if not root.is_dir():
        return []
    meetings = []
    for path in root.iterdir():
        if transcript_queue.eligible(path):
            found = in_folder(path, probe=probe)
        elif path.suffix.lower() == ".mka" and path.is_file() and not path.is_symlink():
            found = in_folder(root, path.resolve(), probe=probe)
        else:
            continue
        if found is not None:
            meetings.append(found)
    return sorted(meetings, key=_order)


def _order(item: Meeting):
    return item.date, item.title.casefold(), str(item.folder)


def catalogue(root: Path, *, state=None, capture: Capture | None = None, running=None, waiting=(), previous_roots=()) -> list[Meeting]:
    """Include incomplete recordings without probing any media."""
    root = root.resolve()
    saved = list_meetings(root, probe=False)
    by_folder = {item.folder: item for item in saved if item.folder != root}
    roots = {root}
    pending = recovery.pending(root, include_unavailable=True)
    transcripts = transcript_queue.catalogue(root, state=state)
    for path in previous_roots:
        try:
            location = Path(path).resolve()
            if location not in roots:
                roots.add(location)
                pending.extend(recovery.pending(location, include_unavailable=True))
                transcripts.extend(entry for entry in transcript_queue.catalogue(location, state=state) if entry.pending)
        except OSError as error:
            complain("reading previous meeting folder", error)
    works = {job.journal.meeting_id: job for job in (*waiting, running)
             if job is not None and job.journal is not None}
    current = capture.journal if capture is not None else None
    local = [job.journal for job in works.values()]
    if current is not None:
        local.append(current)
    owned_paths = {journal.path for journal in local}
    journals = {item.meeting_id: item for item in pending if item.path not in owned_paths}
    journals.update((journal.meeting_id, journal) for journal in local)
    active = []
    for journal in journals.values():
        item = by_folder.pop(journal.folder, None)
        if item is None:
            item = _meeting(journal.folder, None, probe=False)
            item = replace(item, date=journal.when, duration=journal.summary[0])
        work = works.get(journal.meeting_id)
        active.append(replace(item, journal=journal, capture=capture if journal is current else None,
                              work=work, queued=work is not None and work is not running))
    transcript_work = {job.transcript.id: job for job in (*waiting, running)
                       if job is not None and job.transcript is not None}
    requests = []
    position = 0
    for entry in sorted(transcripts, key=lambda task: (task.order, task.id)):
        if not entry.pending and (entry.published is None or not entry.published.is_file()):
            continue
        folder = entry.journal.folder
        if entry.pending and not entry.request.source.is_file():
            entry = replace(entry, problem=_("The saved recording could not be read."))
        work = transcript_work.get(entry.id)
        queued = entry.pending and (work is None or work is not running)
        position += int(queued and not entry.problem)
        item = by_folder.pop(folder, None)
        if item is None:
            try:
                item = _meeting(folder, entry.published, entry.request.source, probe=False, fallback=entry.journal.when)
            except (session.SessionError, OSError) as error:
                complain("reading transcription", error)
                continue
        row = replace(item, transcription=entry, source=entry.request.source, path=entry.published or item.path,
                      work=work, queued=queued, position=position if queued else 0)
        if entry.pending:
            requests.append(replace(row, title=entry.request.source.name))
        else:
            active.append(row)
    managed_sources = {task.request.source for task in transcripts}
    loose = (item for item in saved if item.folder == root and item.source not in managed_sources)
    return requests + sorted([*active, *by_folder.values(), *loose], key=_order, reverse=True)


def resolve(query: str, root: Path) -> Meeting:
    candidate = Path(query).expanduser().resolve()
    found = None
    if candidate.is_dir():
        found = in_folder(candidate)
    elif candidate.is_file():
        if candidate.suffix.lower() == ".json":
            scope = meeting_folders.find(candidate.parent)
            source = Path(session.load(candidate).source)
            folder = scope[0] if scope else source.resolve().parent if source.is_file() else candidate.parent
            found = _meeting(folder, candidate, source if source.is_file() else None)
        elif candidate.suffix.lower() == ".mka":
            found = in_folder(candidate.parent, candidate)
    if found is not None:
        return found
    wanted = query.strip().casefold()
    matches = [m for m in list_meetings(root) if wanted and (
        wanted in m.title.casefold() or m.date.isoformat(timespec="seconds").startswith(wanted)
        or wanted in m.folder.name.casefold())]
    if len(matches) == 1:
        return matches[0]
    if not matches:
        raise Failure(_("No meeting matched “{query}”.").format(query=query))
    candidates = "\n".join(f"{item.date:%Y-%m-%d %H:%M}  {item.title}  {jobs.full_path(item.folder)}" for item in matches)
    raise Failure(_("More than one meeting matched “{query}”.").format(query=query), candidates)


def lines(result: jobs.Result) -> list[dict]:
    return [{"start": line.start, "end": line.end, "speaker": line.speaker,
             "name": result.names.get(line.speaker), "text": line.text, "doubts": list(line.doubts)}
            for line in result.segments]


def voices(result: jobs.Result) -> list[dict]:
    found = []
    for voice in speakers.voices(result.segments):
        pieces = timeline.pack((s.start, s.end) for s in result.segments if s.speaker == voice.label)
        proposal = result.proposals.get(voice.label)
        found.append({"label": voice.label, "name": result.names.get(voice.label), "me": voice.label == result.me,
                      "lines": voice.lines, "first": voice.first,
                      "minutes": round(sum(piece.length for piece in pieces) / 60, 6),
                      "proposal": ({"name": proposal.name, "origin": proposal.source,
                                    "heard_seconds": proposal.seconds, "coverage": proposal.share}
                                   if proposal else None)})
    return found


def edit_names(meeting: Meeting, settings, cfg, assignments, cleared, mine) -> jobs.Result:
    first = meeting.open()
    with ExitStack() as stack:
        try:
            stack.enter_context(edits.draft_lease(settings.state, first.source or first.session))
        except OSError as error:
            raise Failure(_("This meeting is being edited in Scriba.")) from error
        result = meeting.open()
        aliases = {alias.casefold(): voice.label for voice in speakers.voices(result.segments)
                   for alias in (voice.label, speakers.shown_label(voice.label),
                                 voice.label.replace("Speaker ", "Parlante "))}

        def label(value):
            try:
                return aliases[value.strip().casefold()]
            except KeyError as error:
                raise Failure(_("Unknown voice “{voice}”.").format(voice=value)) from error

        names = dict(result.names)
        changed = {}
        for item in assignments:
            voice, seen, name = item.partition("=")
            if not seen or not name.strip():
                raise Failure(_("Use --set with a voice and a name, for example “Speaker 1=Ada”."))
            changed[label(voice)] = " ".join(name.split())
        names.update(changed)
        for value in cleared:
            names.pop(label(value), None)
        if mine:
            result.me = label(mine)
        jobs.save_names(result, names, allow_unnamed=True)
        if result.me in changed and result.me in names:
            remembered = speakers.name_to_remember(cfg.my_name, names[result.me])
            if remembered:
                cfg.my_name = remembered
                config.save(cfg, settings.config_file)
        return result
