"""The Transcribe page: the recording, the choices, the expected time, the
work with its steps, and what went wrong said in words.

One page, in four states (a Gtk.Stack): an empty page that asks for a recording (an Adw.StatusPage with
"Open…", and the whole window takes a file dropped on it), the choices
(libadwaita's rows in boxed lists, as GNOME's converters have them:
Switcheroo, Constrict, Video Trimmer), the work (a status page with the
spinner, the bar and one row per step) and a failure (a status page with
the reason). The result is a page of its own, pushed on top
(gui/result.py).

The disk and the engines are never touched from here: the recording is
read, the cards tested and the work done in threads (ui.run_in_thread),
through the window's Backend (app/backend.py); the work's Progress is read
four times a second.
"""

from __future__ import annotations

import threading
import time
from dataclasses import replace
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, GLib, Gtk  # noqa: E402

from scriba import APP_NAME  # noqa: E402
from scriba.app import call_people, cuts, jobs, meeting_folders, transcript_queue  # noqa: E402
from scriba.app.meeting_work import Work  # noqa: E402
from scriba.app.task import Cancelled, Failure  # noqa: E402
from scriba.core import estimate, speech_languages  # noqa: E402
from scriba.data.timing import clock  # noqa: E402
from .input_style import align_number  # noqa: E402
from scriba.i18n import _  # noqa: E402

from .style_values import SPACE_XL  # noqa: E402
from .trim_range import TrimRange, choose_trim  # noqa: E402
from .ui import (choose_folder, documents_folder, escape, recordings_folder, report, run_in_thread,  # noqa: E402
                 show_qualities)

CLAMP = 520
TICK_MS = 250
MAX_SPEAKERS = 12


def property_row(title: str) -> Adw.ActionRow:
    """A «what: value» row (libadwaita's `property` class): the value is
    the subtitle, shown as the main text."""
    row = Adw.ActionRow(use_markup=False, title=title, css_classes=["property"])
    return row


class TranscribePage(Adw.Bin):
    def __init__(self, window):
        super().__init__()
        self.window = window
        self.app = window.app
        self.backend = window.backend
        self.source: Path | None = None
        self.media = None                   # ffmpeg.Media of the source, once read
        self._speaker_count_override: int | None = None
        self.out_override: Path | None = None
        self._reading = 0                   # which reading of a file is the current one
        self._opening: object | None = None  # pending choice, before it replaces the current file
        self._inspect_cancel: threading.Event | None = None
        self._submitting = False
        self._discarding = set()
        self.cards = window.cards           # the test of the graphics cards (gui/cards.py)
        self.job = None                    # (progress, cancel, began, estimated, request) while working
        self._work = None
        self._tick_id = 0

        self.stack = Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE)
        self.stack.add_named(self._empty(), "empty")
        self.stack.add_named(self._setup(), "setup")
        self.stack.add_named(self._working(), "working")
        self.stack.add_named(self._failed(), "failed")
        self.set_child(self.stack)
        self.cards.connect("changed", lambda _test: self._cards_changed())
        self._was_missing = bool(self.backend.missing())
        self._unsubscribe_downloads = self.app.downloads.subscribe(self._models_changed)
        self.show_start()
        # the cards whisper sees, once: the estimate and the preferences name them
        self._devices_cancel = threading.Event()
        run_in_thread(lambda: self.backend.devices(cancelled=self._devices_cancel), self._devices_ready)

    def _devices_ready(self, _found, error) -> None:
        if not self._devices_cancel.is_set() and not self.app.closing and error is None:
            self.refresh_estimate()

    @property
    def cfg(self):
        return self.app.cfg

    @property
    def busy(self) -> bool:
        return self.job is not None or self._submitting

    # -- the states ------------------------------------------------------------------

    def show_start(self) -> None:
        """File choices stay accessible while the application prepares the models."""
        if getattr(self.app, "closing", False):
            return
        if not self.busy:
            self.stack.set_visible_child_name("setup" if self.source is not None else "empty")
            self._update_model_gate()
            if not self.backend.missing():
                self.cards.start_if_needed()
        self.window.page_changed()

    def _missing_models(self):
        """The models the work as chosen cannot do without and that are not
        here: the backend's answer (jobs.needed_models), no rule of the window's."""
        return self.backend.missing_for(self.cfg)

    def _update_model_gate(self):
        missing = self._missing_models()
        self.models_needed.set_visible(bool(missing))
        self.models_needed.set_subtitle(_(
            "Download the missing models, or choose Fast if only the Precise model is missing."))
        self.start_button.set_sensitive(self.media is not None and not missing and not self.busy
                                        and self._trim_cancel is None and self._opening is None)

    def _models_changed(self, _state):
        missing = bool(self.backend.missing())
        if getattr(self.app, "closing", False):
            self._was_missing = missing
            return
        if self._was_missing and not missing:
            self.window.toast(_("The models are ready: open a recording to transcribe it."))
        self._was_missing = missing
        if not self.busy:
            self.show_start()
            self.refresh_estimate()

    def clear(self) -> None:
        self._detach_job()
        """Back to the empty page, for a new recording."""
        self.cancel_inspection()
        self.source, self.media, self.out_override = None, None, None
        self._speaker_count_override = None
        self.show_start()

    def settings_changed(self) -> None:
        """A preference changed (the card, the quality, the folder, a model
        downloaded): the rows say it again."""
        if self.source is not None and not self.busy:
            self.cfg.terms = self.terms_row.get_text().strip()      # typed and not saved yet: kept
            self._load_choices()
            self._show_out()
            self.refresh_estimate()
            self._show_device()

    def stop_all(self) -> None:
        """The window closes: the test of the cards and the work stop (their
        programs are terminated, their temporary folders go)."""
        if self._listening_cancel is not None:
            self._listening_cancel.set()
        if self._trim_cancel is not None:
            self._trim_cancel.set()
        self._devices_cancel.set()
        self.cancel_inspection()
        self.cards.stop()
        # A failed recording/export can abort shutdown. Keep model updates
        # connected while the application still owns this page.
        self._detach_job()

    def cancel_inspection(self) -> None:
        """Invalidate the reader before requesting termination of its subprocess."""
        self._opening = None
        self._reading += 1
        if self._inspect_cancel is not None:
            self._inspect_cancel.set()
            self._inspect_cancel = None

    def _empty(self) -> Gtk.Widget:
        page = Adw.StatusPage(icon_name="audio-x-generic-symbolic", title=_("Transcribe a Recording"),
                              description=escape(_("Open an audio or video file, or drop it here: a Teams mp4, an "
                                                   "OBS mkv, a phone's m4a, an mp3 or a wav. Nothing leaves this "
                                                   "computer.")))
        button = Gtk.Button(label=_("Open…"), halign=Gtk.Align.CENTER, css_classes=["pill", "suggested-action"])
        button.connect("clicked", lambda *_: self.window.choose_file())
        page.set_child(button)
        self.empty_page = page
        return page

    # -- the choices -----------------------------------------------------------------

    def _setup(self) -> Gtk.Widget:
        page = Adw.PreferencesPage()

        group = Adw.PreferencesGroup()
        self.file_row = Adw.ActionRow(use_markup=False, title_lines=2, subtitle_lines=2)
        self.file_icon = Gtk.Image(icon_name="audio-x-generic-symbolic")
        self.file_row.add_prefix(self.file_icon)
        change = Gtk.Button(icon_name="document-open-symbolic", tooltip_text=_("Open Another Recording…"),
                            valign=Gtk.Align.CENTER, css_classes=["flat"])
        change.connect("clicked", lambda *_: self.window.choose_file())
        self.file_row.add_suffix(change)
        self.listening_button = Gtk.Button(icon_name="media-playback-start-symbolic",
                                          tooltip_text=_("Create Listening Copy"), visible=False,
                                          valign=Gtk.Align.CENTER, css_classes=["flat"])
        self.listening_button.connect("clicked", lambda *_args: self._create_listening_copy())
        self.file_row.add_suffix(self.listening_button)
        self._listening_cancel = None
        group.add(self.file_row)
        self.trim_row = Adw.ActionRow(use_markup=False, visible=False)
        self.trim_button = Gtk.Button(label=_("Edit Trim…"), valign=Gtk.Align.CENTER)
        self.trim_button.connect("clicked", lambda *_args: self._edit_trim())
        self.trim_row.add_suffix(self.trim_button)
        group.add(self.trim_row)
        self.trim_preview = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, visible=False)
        self.trim_control = None
        self.cut = None
        group.add(self.trim_preview)
        self._trim_cancel = None
        self.device_row = Adw.ActionRow(use_markup=False, title=_("Graphics Card"), subtitle_lines=5)
        self.device_icon = Gtk.Image(icon_name="video-display-symbolic")
        self.device_row.add_prefix(self.device_icon)
        self.device_spinner = Adw.Spinner(visible=False)
        self.device_row.add_suffix(self.device_spinner)
        group.add(self.device_row)
        self.estimate_row = property_row(_("Expected Time"))
        group.add(self.estimate_row)
        page.add(group)

        group = Adw.PreferencesGroup(title=escape(_("Transcription")))
        self._language_codes = tuple(speech_languages.LANGUAGES)
        labels = [_(name) for name, _media in speech_languages.LANGUAGES.values()]
        self.language_row = Adw.ComboRow(use_markup=False, title=_("Language"), enable_search=True,
                                         model=Gtk.StringList.new(labels))
        self.language_row.connect("notify::selected", lambda r, _p: self._chose(
            "speech_language", self._language_codes[r.get_selected()]))
        group.add(self.language_row)
        self.quality_row = Adw.ComboRow(use_markup=False, title=_("Quality"))
        self._qualities: list[str] = []
        self.quality_row.connect("notify::selected", lambda r, _p: r.get_selected() < len(self._qualities) and
                                 self._chose("quality", self._qualities[r.get_selected()]))
        group.add(self.quality_row)
        self.video_row = Adw.SwitchRow(use_markup=False, title=_("Video with Subtitles"), visible=False,
                                       subtitle=_("A copy of the video with the subtitles inside (mkv)"))
        self.video_row.connect("notify::active", lambda r, _p: self._chose("subtitled_video", r.get_active()))
        group.add(self.video_row)
        page.add(group)

        # how many people: the engine's speaker_count (app/jobs.py), 0 for automatic
        group = Adw.PreferencesGroup(title=escape(_("People Speaking")), description=escape(_(
            "Count the people who can really be heard in the recording, you included: not everyone connected to "
            "the call.")))
        # what the recording read in its call (app/call_people.py): said, the number proposed below
        self.call_row = Adw.ActionRow(use_markup=False, subtitle_lines=0, visible=False)
        self.call_row.add_prefix(Gtk.Image(icon_name="system-users-symbolic", css_classes=["accent"]))
        group.add(self.call_row)
        self.voices_row = Adw.SwitchRow(use_markup=False, title=_("Tell the Voices Apart"),
                                        subtitle=_("Speaker 1, 2, 3…: the names are given afterwards"))
        self.voices_row.connect("notify::active", lambda r, _p: self._chose("speakers", r.get_active()))
        group.add(self.voices_row)
        self.automatic_row = Adw.SwitchRow(use_markup=False, title=_("Automatic Count"),
                                           subtitle=_("The app counts the voices it hears"))
        self.automatic_row.connect("notify::active", lambda r, _p: self._chose(
            "speaker_count", 0 if r.get_active() else int(self.count_row.get_value())))
        group.add(self.automatic_row)
        self.count_row = align_number(Adw.SpinRow.new_with_range(1, MAX_SPEAKERS, 1))
        self.count_row.set_title(_("How Many People"))
        self.count_row.set_subtitle(_("If you know how many, the voices come out better"))
        self.count_row.connect("notify::value", lambda r, _p: self._counted(int(r.get_value())))
        group.add(self.count_row)
        page.add(group)

        group = Adw.PreferencesGroup(title=escape(_("Terms and Names")),
                                     description=escape(_("Names, acronyms and words of the trade to be written "
                                                          "right, separated by commas: the client, the project's "
                                                          "code, the surnames of those in the call. They are not "
                                                          "used to count the voices.")))
        self.terms_row = Adw.EntryRow(use_markup=False, title=_("Terms, separated by commas"))
        group.add(self.terms_row)
        page.add(group)

        group = Adw.PreferencesGroup(title=escape(_("Files")))
        self.folder_row = Adw.ActionRow(use_markup=False, title=_("Folder for the Files"), subtitle_lines=2)
        self.folder_row.add_prefix(Gtk.Image(icon_name="folder-symbolic"))
        self.folder_reset = Gtk.Button(icon_name="edit-undo-symbolic", tooltip_text=_("Back to the Usual Folder"),
                                       valign=Gtk.Align.CENTER, css_classes=["flat"], visible=False)
        self.folder_reset.connect("clicked", lambda *_: self._set_out(None))
        self.folder_row.add_suffix(self.folder_reset)
        folder = Gtk.Button(icon_name="folder-open-symbolic", tooltip_text=_("Choose a Folder…"),
                            valign=Gtk.Align.CENTER, css_classes=["flat"])
        folder.connect("clicked", lambda *_args: choose_folder(self.window, _("Choose the Folder for the Files"),
                                                           str(self.out_folder()), lambda p: self._set_out(Path(p))))
        self.folder_row.add_suffix(folder)
        group.add(self.folder_row)
        page.add(group)

        group = Adw.PreferencesGroup()
        self.models_needed = Adw.ActionRow(use_markup=False, title=_("Models Needed for This Transcription"), subtitle_lines=0)
        manage = Gtk.Button(label=_("Models"), valign=Gtk.Align.CENTER)
        manage.connect("clicked", lambda *_: self.window.show_models())
        self.models_needed.add_suffix(manage)
        group.add(self.models_needed)
        self.start_button = Gtk.Button(label=_("Transcribe"), halign=Gtk.Align.CENTER,
                                       css_classes=["pill", "suggested-action"])
        self.start_button.connect("clicked", lambda *_: self.start())
        group.add(self.start_button)
        page.add(group)
        self.setup_page = page
        return page

    def _load_choices(self) -> None:
        """The rows as the settings have them (remembered from last time)."""
        cfg = self.cfg
        self._loading = True
        try:
            code = cfg.speech_language if cfg.speech_language in speech_languages.LANGUAGES else speech_languages.DEFAULT
            self.language_row.set_selected(self._language_codes.index(code))
            self.quality_row.set_visible(True)
            self._qualities = show_qualities(self.quality_row, cfg)
            self.voices_row.set_active(cfg.speakers)
            self._load_count()
            self.video_row.set_active(cfg.subtitled_video)
            self.terms_row.set_text(cfg.terms)
        finally:
            self._loading = False

    def _chose(self, name: str, value) -> None:
        if getattr(self, "_loading", False):
            return
        setattr(self.cfg, name, value)
        if name == "speaker_count":
            self._speaker_count_override = value
        self._show_count()
        self._update_model_gate()
        self.refresh_estimate()

    def _counted(self, people: int) -> None:
        if not self.automatic_row.get_active():
            self._chose("speaker_count", people)

    def _call(self) -> call_people.Read | None:
        """What the recording read in its call, the user's own name left out."""
        return call_people.read(self.media, self.cfg.my_name) if self.media is not None else None

    def _speaker_count(self) -> int:
        return call_people.proposed_count(self._speaker_count_override, self._call(), self.cfg.speaker_count,
                                          MAX_SPEAKERS)

    def _load_count(self) -> None:
        loading, self._loading = getattr(self, "_loading", False), True
        try:
            count = self._speaker_count()
            self.automatic_row.set_active(count < 1)
            self.count_row.set_value(count or 2)
            self._show_count()
        finally:
            self._loading = loading

    def _show_call(self) -> None:
        """The row of what the call read; hidden for any other file."""
        found = self._call()
        self.call_row.set_visible(found is not None)
        if found is not None:
            title, subtitle = call_people.said(found, self._speaker_count(), voices=self.voices_row.get_active())
            self.call_row.set_title(title)
            self.call_row.set_subtitle(subtitle)

    def _show_count(self) -> None:
        """The number counts only when the voices are told apart, and is
        typed only when it is not automatic."""
        voices = self.voices_row.get_active()
        self._show_call()
        self.automatic_row.set_sensitive(voices)
        self.count_row.set_sensitive(voices and not self.automatic_row.get_active())

    def remember(self) -> None:
        """What the rows say, kept in the settings for next time."""
        if self.source is not None:
            self.cfg.terms = self.terms_row.get_text().strip()
        self.app.save_config()

    def out_folder(self) -> Path:
        if self.out_override is not None:
            return self.out_override
        if self.cfg.output_folder:
            return Path(self.cfg.output_folder)
        home = self._home()
        if home is not None:
            return home / self.source.stem      # as named at the start: the work takes a free name if it is taken
        return jobs.default_folder(self.source, documents_folder()) if self.source else documents_folder()

    def _home(self) -> Path | None:
        """Scriba's folder for the recordings, when the files of this one go
        in a folder of their own there (app/jobs.py, home_folder): a file
        kept elsewhere, no folder chosen, the preference so; not a recording
        of Scriba's own (its tracks say whose they are), which stays with
        its files wherever it is."""
        if (self.source is None or self.out_override is not None or self.cfg.output_folder
                or self.cfg.elsewhere != "scriba" or getattr(self.media, "roles", ())):
            return None
        home = recordings_folder(self.cfg)
        return home if jobs.elsewhere(self.source, home) else None

    def _set_out(self, folder: Path | None) -> None:
        self.out_override = folder
        self._show_out()

    def _show_out(self) -> None:
        self.folder_row.set_subtitle(jobs.full_path(self.out_folder()))
        self.folder_reset.set_visible(self.out_override is not None)

    # -- a recording ---------------------------------------------------------------

    def update_moved_source(self, old: Path | None, new: Path | None) -> None:
        if (old is None or new is None or self.source is None
                or old.resolve() != self.source.resolve() or str(old) == str(new)):
            return
        self.source = new
        if self.out_override is not None:
            self.out_override = meeting_folders.rebase(self.out_override.resolve(), old.resolve().parent, new.parent)
        self.cfg.last_folder = str(new.parent)
        self.app.save_config()
        self.file_row.set_title(new.name)
        facts, separator, _old_folder = self.file_row.get_subtitle().rpartition(" · ")
        self.file_row.set_subtitle(facts + separator + jobs.full_path(new.parent))
        self._show_out()

    def _can_open(self) -> bool:
        if self._trim_cancel is not None:
            self.window.toast(_("Trimming the recording…"))
            return False
        return True

    def open(self, path: str, *, edit_trim=False) -> None:
        """A recording chosen, dropped or given on the command line."""
        if getattr(self.app, "closing", False) or not self._can_open():
            return
        source = Path(path)
        choice = self._opening = object()
        self.start_button.set_sensitive(False)

        def checked(exists, error):
            if self._opening is not choice or self.app.closing:
                return
            self._opening = None
            if error is not None:
                report("checking the recording", error)
                self.window.toast(_("The recording cannot be read: {error}").format(error=error))
            elif not exists:
                self.window.toast(_("“{name}” is not a file that can be transcribed.").format(name=source.name or path))
            elif self._can_open():
                self._open_file(source, edit_trim=edit_trim)
                return
            self._update_model_gate()

        try:
            run_in_thread(source.is_file, checked)
        except Exception as error:
            checked(None, error)

    def _open_file(self, source: Path, *, edit_trim: bool) -> None:
        self._detach_job()
        self.cancel_inspection()
        if self._listening_cancel is not None:
            self._listening_cancel.set()
            self._listening_cancel = None
        self.listening_button.set_visible(False)
        self.trim_row.set_visible(False)
        self.trim_preview.set_visible(False)
        if source != self.source:
            self._speaker_count_override = None
        self.source, self.media, self.out_override = source, None, None
        self.cfg.last_folder = str(source.parent)
        self._load_choices()
        self.file_row.set_title(source.name)
        self.file_row.set_subtitle(_("Reading the recording…"))
        self.file_row.remove_css_class("error")
        self.file_icon.set_from_icon_name("audio-x-generic-symbolic")
        self.video_row.set_visible(False)
        self.start_button.set_sensitive(False)
        self.estimate_row.set_subtitle(_("Reading the recording…"))
        self._show_out()
        self._show_device()
        self.show_start()
        reading = self._reading
        cancel = self._inspect_cancel = threading.Event()

        def inspect():
            media = self.backend.inspect(source, cancelled=cancel)
            cut = cuts.inspect(source, media, cancel) if source.suffix.lower() == ".mka" and media.roles else None
            return media, jobs.listening_copy(source, media, cancel), cut

        try:
            run_in_thread(inspect, lambda result, error: self._read(reading, result, error, edit_trim=edit_trim))
        except Exception as error:
            self._read(reading, None, error)

    def _read(self, reading: int, result, error, *, edit_trim=False) -> None:
        if reading != self._reading or getattr(self.app, "closing", False):
            return                          # another recording was opened meanwhile
        self._inspect_cancel = None
        if isinstance(error, Cancelled):
            return
        if error is not None:
            report("reading the recording", error)
            self.file_row.set_subtitle(str(error) if isinstance(error, Failure) else
                                       _("The recording cannot be read: {error}").format(error=error))
            self.file_row.add_css_class("error")
            self.estimate_row.set_subtitle("")
            return
        media, listening, self.cut = result
        self.media = media
        self._load_count()
        self.listening_button.set_sensitive(True)
        self.listening_button.set_visible(bool(media.roles and self.source.suffix.lower() == ".mka"
                                               and listening == self.source))
        self._show_trim()
        kind = _("video") if media.video else _("audio")
        self.file_icon.set_from_icon_name("video-x-generic-symbolic" if media.video else "audio-x-generic-symbolic")
        facts = [clock(media.duration), kind]
        if len(media.roles) > 1:
            mine = sum(1 for t in media.roles if t.role == "me")
            facts.append(_("{n} tracks: your microphone and the computer's sound").format(n=len(media.roles))
                         if mine else _("{n} tracks").format(n=len(media.roles)))
        facts.append(jobs.full_path(self.source.parent))
        self.file_row.set_subtitle(" · ".join(facts))
        self.video_row.set_visible(media.video)
        self._update_model_gate()
        self.refresh_estimate()
        if edit_trim:
            if self.cut is not None and self.cut.original is not None:
                self._edit_trim()
            else:
                self.window.toast(_("The complete recording is missing."))

    def _show_trim(self):
        if self.trim_control is not None:
            self.trim_preview.remove(self.trim_control)
            self.trim_control = None
        cut = self.cut
        self.trim_row.set_visible(bool(cut and cut.duration > 0))
        self.trim_preview.set_visible(False)
        if cut is None:
            return
        self.trim_row.set_title(_("Trimmed Recording") if cut.trimmed else _("Whole Recording"))
        self.trim_row.set_subtitle(
            _("Original in Previous revisions") if cut.trimmed and cut.original is not None else
            _("The exact trim times are unavailable.") if cut.trimmed and cut.selection is None else "")
        self.trim_button.set_sensitive(cut.original is not None)
        if cut.trimmed and cut.selection is not None:
            self.trim_control = TrimRange(cut.duration, cut.selection, cut.call, source=cut.original)
            self.trim_preview.append(self.trim_control)
            self.trim_preview.set_visible(True)

    def _edit_trim(self):
        cut = self.cut
        if cut is None or cut.original is None or self._trim_cancel is not None:
            return
        def apply(interval):
            if self.cut is cut:
                self._trim(*interval)

        choose_trim(self.window, cut.duration, cut.proposal, cut.call, apply, source=cut.original)

    def _trim(self, start, end):
        if (self.source is None or self.media is None or self.busy or getattr(self.app, "closing", False)
                or self._trim_cancel is not None or self._listening_cancel is not None):
            return
        if self.cut is None or self.cut.selection == (start, end):
            return
        source = self.source
        cancel = self._trim_cancel = threading.Event()
        self.trim_row.set_sensitive(False)
        self.trim_button.set_label(_("Trimming the recording…"))
        self.listening_button.set_sensitive(False)
        self.start_button.set_sensitive(False)

        def done(cut, error):
            self._trim_cancel = None
            if getattr(self.app, "closing", False):
                return
            self.trim_row.set_sensitive(True)
            self.trim_button.set_label(_("Edit Trim…"))
            self.listening_button.set_sensitive(True)
            if error is None:
                self.open(str(cut))
            else:
                self._update_model_gate()
                if not isinstance(error, Cancelled):
                    self.window.toast(str(error))

        self._run_media_work(("trim", source), lambda: self.backend.trim(source, start, end, cancel), done, cancel)

    def _create_listening_copy(self):
        source = self.source
        if source is None or self._listening_cancel is not None or self._trim_cancel is not None:
            return
        self.listening_button.set_sensitive(False)
        cancel = self._listening_cancel = threading.Event()

        def done(path, error):
            if cancel is not self._listening_cancel:
                return
            self._listening_cancel = None
            self.listening_button.set_sensitive(True)
            if error is None:
                self.listening_button.set_visible(False)
                self.window.toast(_("Listening copy saved: {name}").format(name=path.name))
            elif not isinstance(error, Cancelled):
                self.window.toast(str(error))

        self._run_media_work(("mix", source), lambda: self.backend.listening_mix(source, cancel), done, cancel)

    def _run_media_work(self, key, run, done, cancel):
        queued = self.window.work.enqueue(Work(key, run, done, cancel))
        if not queued:
            done(None, Cancelled())
        self.window.page_changed()

    def request(self) -> jobs.Request:
        home = self._home()
        request = self.backend.request(self.cfg, self.source, None if home else self.out_folder(),
                                       bool(self.media and self.media.video))
        return replace(request, home=home, speaker_count=self._speaker_count() or None)

    def refresh_estimate(self) -> None:
        if self.source is None or self.media is None:
            return
        if self._missing_models():
            self.estimate_row.set_subtitle(_("Waiting for the models selected above."))
            return
        request = self.request()
        seconds = self.backend.estimate(self.media.duration, request)
        text = _("{about} for {duration} of audio").format(about=estimate.about(seconds).capitalize(),
                                                           duration=clock(self.media.duration))
        if self.backend.first_estimate(request):
            text += " · " + _("a first estimate: not yet timed on this device")
        self.estimate_row.set_subtitle(text)
        self._show_device()

    # -- where whisper works: the test of the cards ---------------------------------

    def _cards_changed(self) -> None:
        """The test of the cards started, ended or failed: the row says it, and
        the estimate follows the speed just measured."""
        if getattr(self.app, "closing", False):
            self.window.page_changed()
            return
        if self.source is not None and self.media is not None:
            self.refresh_estimate()
        else:
            self._show_device()
        if not self.busy:
            self.cards.start_if_needed()    # a cancelled test can finish after the transcription
        self.window.page_changed()

    def _show_device(self) -> None:
        cfg = self.cfg
        chosen = cfg.device or cfg.measured_device
        testing = self.cards.running is not None
        self.device_spinner.set_visible(testing)
        self.device_row.remove_css_class("warning")
        if testing and not cfg.device:
            self.device_row.set_subtitle(_("Testing the graphics cards on a sample of speech, to choose "
                                           "the fastest that writes it right…"))
            return
        if self.cards.failed and not chosen:
            self.device_row.add_css_class("warning")
            self.device_row.set_subtitle(_("The test of the graphics cards failed: {reason}").format(
                reason=self.cards.failed))
            return
        if not chosen:
            self.device_row.set_subtitle(_("Not tested yet: the test runs once the models are there."))
            return
        # an hour as most meetings are done: with the voices
        request = replace(self.backend.request(cfg, self.source or Path("meeting"), None, False), speakers=True)
        hour = estimate.about(self.backend.hour(request))
        self.device_icon.set_from_icon_name("computer-symbolic" if chosen == "cpu" else "video-display-symbolic")
        if chosen == "cpu":
            text = _("We will use the processor: an hour of audio in {about}.").format(about=hour)
        else:
            text = _("We will use the {card}: an hour of audio in {about}.").format(card=chosen, about=hour)
        if cfg.device:
            text += " " + _("(chosen in the preferences)")
        else:
            text = " ".join([text, *self.cards.notes])
        self.device_row.set_subtitle(text)

    # -- the work ------------------------------------------------------------------

    def _working(self) -> Gtk.Widget:
        self.work_page = Adw.StatusPage()
        self.work_page.set_paintable(Adw.SpinnerPaintable(widget=self.work_page))
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=SPACE_XL)
        self.work_bar = Gtk.ProgressBar(show_text=True)
        box.append(self.work_bar)
        self.steps = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE, css_classes=["boxed-list"])
        box.append(self.steps)
        self.cancel_button = Gtk.Button(label=_("Cancel"), halign=Gtk.Align.CENTER, css_classes=["pill"])
        self.cancel_button.connect("clicked", lambda *_: self.cancel())
        box.append(self.cancel_button)
        self.work_page.set_child(Adw.Clamp(maximum_size=CLAMP, child=box))
        return self.work_page

    def start(self) -> None:
        if getattr(self.app, "closing", False) or self._opening is not None:
            return
        if self.app.installing:
            self.window.toast(_("An update is starting: wait for {app} to open again.").format(app=APP_NAME))
            return
        if self.busy or self.source is None or self.media is None or self._trim_cancel is not None:
            return
        if self._missing_models():
            self.window.show_models()
            return
        self.remember()
        request = self.request()
        reading = self._reading
        root = recordings_folder(self.cfg)
        if self.cfg.remember_queue_root(root):
            self.app.save_config()
        self._submitting = True
        self.start_button.set_sensitive(False)
        self.cards.stop()
        self.window.page_changed()

        def accepted(item, error):
            self._submitting = False
            if getattr(self.window, "_closing", False) and not self.app.closing:
                return
            if item is not None and self.cfg.remember_queue_root(item.journal.folder.parent):
                self.app.save_config()
            if self.app.closing:
                return
            if error is not None:
                report("queuing transcription", error)
                self._update_model_gate()
                if self._reading == reading:
                    self.failed_page.set_description(escape(str(error)))
                    self.stack.set_visible_child_name("failed")
                else:
                    self.window.toast(str(error))
                self.window.page_changed()
                return
            work = self.resume_request(item)
            if work is not None and self._reading == reading:
                self._show_work(work)
            self._refresh_library()
            self.window.page_changed()

        try:
            run_in_thread(lambda: transcript_queue.enqueue(request, root, self.window.work.lock_path.parent), accepted)
        except Exception as error:
            accepted(None, error)

    def resume_request(self, item):
        if self.app.closing or item.id in self._discarding or item.problem or not item.pending:
            return None
        pool = self.window.work
        if (existing := pool.get(item.key)) is not None:
            return existing

        def done(result, error):
            self._transcribed(work, result, error)

        work = pool.transcribe(self.backend, item, done)
        pool.enqueue(work)
        self.cards.stop()
        return work

    def _refresh_library(self):
        library = getattr(self.window, "meetings", None)
        if library is not None:
            library.refresh(force=True)

    def _show_work(self, work):
        request = work.transcript.request
        estimated = self.backend.estimate(self.media.duration, request)
        self._work = work
        self.job = (work.progress, work.cancel, time.monotonic(), estimated, request)
        self.work_page.set_title(_("Transcribing {name}").format(name=self.source.name))
        self.work_page.set_description(escape(_("Starting…")))
        self.work_bar.set_fraction(0.0)
        self.cancel_button.set_sensitive(True)
        self._step_rows: dict[str, tuple] = {}
        self._build_steps(jobs.stages_for(request))
        self.stack.set_visible_child_name("working")
        self._tick_id = GLib.timeout_add(TICK_MS, self._tick)

    def _build_steps(self, stages) -> None:
        while (row := self.steps.get_row_at_index(0)) is not None:
            self.steps.remove(row)
        self._step_rows = {}
        names = jobs.stage_names()
        for stage in stages:
            row = Adw.ActionRow(use_markup=False, title=names.get(stage, stage))
            spinner = Adw.Spinner(visible=False)
            done = Gtk.Image(icon_name="object-select-symbolic", css_classes=["success"], visible=False)
            row.add_suffix(spinner)
            row.add_suffix(done)
            row.add_css_class("dim-label")
            self.steps.append(row)
            self._step_rows[stage] = (row, spinner, done)
        self._shown_stages = tuple(stages)

    def _tick(self) -> bool:
        if self.job is None:
            self._tick_id = 0
            return False
        progress, cancel, began, estimated, _request = self.job
        now = progress.snapshot()
        if tuple(now["stages"]) != self._shown_stages:
            self._build_steps(now["stages"])
        overall = progress.overall()
        self.work_bar.set_fraction(overall)
        self.work_bar.set_text(f"{overall:.0%}")
        names = jobs.stage_names()
        for stage, (row, spinner, done) in self._step_rows.items():
            finished, current = stage in now["finished"], stage == now["stage"] and stage not in now["finished"]
            spinner.set_visible(current)
            done.set_visible(finished and stage not in now["skipped"])
            if finished or current:
                row.remove_css_class("dim-label")
            if stage in now["skipped"]:
                row.set_subtitle(_("Not needed"))
            elif finished:
                row.set_subtitle(estimate.span(now["finished"][stage]))
            elif current and now["state"] == "loading":
                row.set_subtitle(_("Loading the model"))
            elif current:
                row.set_subtitle(f"{now['fraction']:.0%}")
        if cancel.is_set():
            self.work_page.set_description(escape(_("Stopping…")))
        elif self._work is not self.window.work.active:
            text = (_("Waiting for the Graphics Card Test to Stop…") if self.cards.running is not None
                    else _("Transcription Queued"))
            self.work_page.set_description(escape(text))
        elif now["stage"] is not None:
            left = estimate.remaining(estimated, time.monotonic() - began, overall)
            self.work_page.set_description(escape(_("{step}: {about} to go").format(
                step=names.get(now["stage"], now["stage"]), about=estimate.about(left))))
        return True

    def cancel(self) -> None:
        if self.job is not None:
            self.cancel_button.set_sensitive(False)
            self.work_page.set_description(escape(_("Stopping…")))
            self.discard_request(self._work.transcript)

    def discard_request(self, item):
        if item.id in self._discarding:
            return
        self._discarding.add(item.id)
        work = self.window.work.get(item.key)
        if work is not None and work is self.window.work.active:
            work.discard = True
            work.cancel.set()
            return
        if work is not None:
            self.window.work.remove(work)

        def discarded(_removed, error):
            self._discarding.discard(item.id)
            if work is not None:
                self._transcribed(work, None, error or Cancelled())
            elif error is not None:
                self.window.toast(str(error))
            self._refresh_library()
            self.window.page_changed()

        run_in_thread(lambda: transcript_queue.discard(item), discarded)

    def retry_request(self, item, *, confirmed=False):
        if item.confirmation and not confirmed:
            dialog = Adw.AlertDialog(heading=_("Resume Transcription?"), body=item.review(),
                                     body_use_markup=False)
            dialog.add_response("cancel", _("Cancel"))
            dialog.add_response("resume", _("Resume Transcription"))
            dialog.set_close_response("cancel")
            dialog.set_default_response("cancel")
            dialog.connect("response", lambda _d, answer: answer == "resume" and self.retry_request(
                item, confirmed=True))
            dialog.present(self.window)
            return

        def retried(ready, error):
            if error is not None:
                self.window.toast(str(error))
            elif ready:
                self.resume_request(replace(item, problem="", confirmation=False))
                self.window.page_changed()
            self._refresh_library()

        run_in_thread(lambda: transcript_queue.retry(item, confirmed=confirmed), retried)

    def _detach_job(self):
        self.job = self._work = None
        if self._tick_id:
            GLib.source_remove(self._tick_id)
            self._tick_id = 0

    def _transcribed(self, work, result, error):
        item = work.transcript
        self._discarding.discard(item.id)
        if getattr(self.window, "_closing", False) and not self.app.closing:
            return
        focused = self._work is work
        if focused:
            self._detach_job()
            self.stack.set_visible_child_name("setup")
        self._refresh_library()
        if getattr(self.app, "closing", False):
            if error is not None and not isinstance(error, Cancelled):
                report("transcribing", error)
                self.app.block_exit(error)
            return
        if isinstance(error, Cancelled):
            if focused or work.discard:
                self.window.toast(_("Cancelled: no file was written."))
        elif error is not None:
            report("transcribing", error)
            text = str(error) if isinstance(error, Failure) else _("Something went wrong: {error}").format(error=error)
            if focused:
                self.failed_page.set_description(escape(text))
                self.stack.set_visible_child_name("failed")
            self._tell(_("Could Not Transcribe"), text)
        else:
            request = item.request
            if focused:
                self.update_moved_source(Path(request.source), result.source)
                request = replace(request, source=result.source or request.source)
                self.refresh_estimate()
                if not getattr(getattr(self.window, "record", None), "busy", False):
                    self.window.show_result(result, request)
            self._tell(_("Transcript Ready"), request.source.name)
        self.window.page_changed()

    def _tell(self, title: str, body: str) -> None:
        """The end of a long work, said outside the window when the user is
        elsewhere (the app's notification: Windows' toasts, the desktop's on
        Linux); a click brings the window back."""
        if self.window.is_active() or not self.app.get_is_registered():
            return
        self.app.notify(title, body, tag="transcription", on_click=self.window.present)

    # -- a failure -----------------------------------------------------------------

    def _failed(self) -> Gtk.Widget:
        self.failed_page = Adw.StatusPage(icon_name="dialog-error-symbolic", title=_("Could Not Transcribe"))
        back = Gtk.Button(label=_("Back"), halign=Gtk.Align.CENTER, css_classes=["pill"])
        back.connect("clicked", lambda *_: self.show_start())
        self.failed_page.set_child(back)
        return self.failed_page
