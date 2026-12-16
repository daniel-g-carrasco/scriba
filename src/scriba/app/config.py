"""Scriba's settings and migrations for the historical JSON at the root."""

import copy
from collections.abc import Callable
from dataclasses import dataclass, field, fields
from pathlib import Path

from scriba.core import speech_languages

from . import custom_models, settings
from .settings import Notice as Notice, backup_file as backup_file

CONFIG_VERSION = 4
UPDATE_CHECK_INTERVAL_MINUTES = 30
MIGRATIONS: dict[int, Callable[[dict], dict]] = {1: lambda data: {"diarization_backend": "auto", **data},
                                                 2: lambda data: {"custom_models": [], **data},
                                                 3: lambda data: {"queue_roots": [], **data}}


def _check_backend(value: str) -> None:
    if value not in ("auto", "community", "legacy"):
        raise ValueError("is not a supported diarization backend")


def _check_roots(value):
    if not isinstance(value, list) or not all(isinstance(path, str) and Path(path).is_absolute() for path in value):
        raise ValueError("queue roots must be absolute paths")


@dataclass
class Config(settings.Fields):
    theme: str = "system"                # "system", "light", "dark"
    language: str = ""                   # "" = the desktop language
    keep_running: bool = True            # keep working when the window is closed, if the desktop supports it
    models_download_paused: bool = False # a deliberate pause survives the next launch
    check_updates: bool = True           # Windows: a newer release, at start and when the window comes back
    # ISO date and time of the last successful check (updates.check_stamp;
    # a date alone, as 0.1.2 wrote it, is read as its midnight)
    last_update_check: str = ""
    last_update_offered: str = ""        # version last announced or shown in the update dialog
    last_folder: str = ""                # the folder of the last recording opened, for the next file dialog
    # the transcription's choices, remembered from one to the next
    speech_language: str = speech_languages.DEFAULT
    # a key of models.WHISPER, "turbo" (fast) or "large" (precise), or the id
    # of one of custom_models
    quality: str = "turbo"
    # whisper models of the user's own (app/custom_models.py, Custom.to_json)
    custom_models: list = field(default_factory=list, metadata={"check": custom_models.check_table})
    speakers: bool = True                # tell the voices apart
    diarization_backend: str = field(default="auto", metadata={"check": _check_backend})
    speaker_count: int = 0               # how many voices; 0: found by the engine
    subtitled_video: bool = False        # a copy of a video with the subtitles inside
    my_name: str = "Io"                 # the microphone's name
    terms: str = ""                      # names and acronyms, separated by commas
    term_files: str = ""                 # files of terms read at every transcription, one path a line, in order
    output_folder: str = ""              # "": next to the recording
    # with no output_folder, a file outside the recordings' folder: "scriba",
    # a folder of its own there with a link to the file (jobs.home_folder);
    # "beside", next to the file
    elsewhere: str = "scriba"
    device: str = ""                     # where whisper works: "" the best measured, "cpu", or a card's name
    measured_device: str = ""            # what the test of the cards chose: "" not tested yet, "cpu", a card
    # the recorder's choices
    recordings_folder: str = ""          # "": a Scriba folder in the user's Music (gui/ui.py, recordings_folder)
    queue_roots: list[str] = field(default_factory=list, metadata={"check": _check_roots})
    record_input: bool = True            # the microphone
    record_output: bool = True           # the computer's sound (the others in a call)
    input_device: str = ""               # "": chosen by the app (core/devices.py); else the device's id
    output_device: str = ""              # the same for the output
    follow_call_mute: bool = True        # Windows 11: the microphone's speech not transcribed while muted in the call
    call_stop_minutes: int = 5          # 0: give the prompt without automatic stopping
    teams_names: bool = True             # Windows: propose names from observed Teams speaker borders

    def remember_queue_root(self, root):
        path = str(Path(root).absolute())
        if path in self.queue_roots:
            return False
        self.queue_roots = [*self.queue_roots, path]
        return True

    def term_file_list(self) -> list[str]:
        """The files of terms, in their order, each once."""
        return list(dict.fromkeys(line.strip() for line in self.term_files.splitlines() if line.strip()))

    def set_term_files(self, paths) -> None:
        self.term_files = "\n".join(dict.fromkeys(str(p).strip() for p in paths if str(p).strip()))

STORE = settings.Store(Config, version=CONFIG_VERSION, migrations=MIGRATIONS)
load = STORE.load
save = STORE.save


def migrate(data: dict) -> dict:
    """Bring an older root configuration to the current format."""
    version = data.get("version", 1)
    if type(version) is not int:
        raise ValueError(f"format version {version!r}")
    return STORE.migrate(dict(data), version)


class Saves:
    """Serialize immutable snapshots and merge untouched settings back on the owner thread."""

    def __init__(self, dispatch, report):
        self.dispatch = dispatch
        self.report = report
        self.pending = []

    def submit(self, cfg, path, done=None):
        self.pending.append((cfg, path, copy.deepcopy(cfg), done))
        if len(self.pending) == 1:
            self._start()

    def _start(self):
        cfg, path, before, done = self.pending[0]
        saved = copy.deepcopy(before)

        def finished(_result, error):
            self.pending.pop(0)
            if error is None:
                for target in [cfg, *(entry[2] for entry in self.pending)]:
                    changed = {f.name: getattr(target, f.name) for f in fields(cfg)
                               if getattr(target, f.name) != getattr(before, f.name)}
                    STORE.adopt(target, saved)
                    for name, value in changed.items():
                        setattr(target, name, value)
            else:
                self.report(error)
            if self.pending:
                self._start()
            if done:
                done(error is None)

        self.dispatch(lambda: save(saved, path), finished)
