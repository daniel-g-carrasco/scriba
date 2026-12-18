"""The main window: Record, Transcribe and Meetings, with the Result pushed on top.

The layout is libadwaita's for an app with a few top-level views and a
detail: an Adw.NavigationView whose first page holds an Adw.ViewStack
(Record, Transcribe and Meetings; the view switcher is the header bar's
title, and in a narrow window an Adw.ViewSwitcherBar at the bottom takes
its place), and the Result as a second page with its back button. The
models' download and the work are states of the Transcribe view, not
windows of their own; a recording, once stopped, opens in Transcribe.

On Windows the main window is a plain GTK window, so that it keeps the
system title bar (an AdwApplicationWindow always draws its own, and with
it Windows does not snap the window to the screen edges, nor on
Win+arrows); its content is libadwaita's all the same, and the dialogs
then open as windows of their own, with the system's title bar too
(application.native_windows gives them the content's colour and the
app's icon).
"""

from __future__ import annotations

from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gio, GObject, Gtk  # noqa: E402

from scriba import APP_NAME, WINDOWS  # noqa: E402
from scriba.app.settings import WindowState  # noqa: E402
from scriba.app.meeting_work import MeetingWork  # noqa: E402
from scriba.i18n import _  # noqa: E402

from . import about_widgets, update_widgets  # noqa: E402
from .cards import CardTest  # noqa: E402
from .meetings_page import MeetingsPage  # noqa: E402
from .models_page import ModelsPage, progress_text  # noqa: E402
from .record import RecordPage  # noqa: E402
from .result import ResultPage  # noqa: E402
from .style_values import SPACE_S  # noqa: E402
from .transcribe import TranscribePage  # noqa: E402
from .ui import drive_meeting_work, file_dialog_done, header_bar, report, run_in_thread  # noqa: E402
from .ui import open_path as ui_open_path  # noqa: E402

# the kinds of file the dialog offers first; any file can still be chosen
MEDIA_TYPES = ("audio/*", "video/*")
MEDIA_SUFFIXES = ("mkv", "mp4", "m4a", "mp3", "wav", "webm", "ogg", "opus", "flac", "mov", "aac", "wma")

_WindowBase = Gtk.ApplicationWindow if WINDOWS else Adw.ApplicationWindow


class MainWindow(_WindowBase):
    def __init__(self, app):
        # Leave room for the header at 250% on Windows (550sp becomes 687.5 logical pixels).
        super().__init__(application=app, title=APP_NAME, default_width=720, default_height=820)
        self.app = app
        self.backend = app.backend
        self.work = MeetingWork(app.paths.state)
        self._state_file = app.paths.window_state_file
        self._restore_state()
        self.connect("close-request", self._on_close)
        self._closing = False

        self.toasts = Adw.ToastOverlay()
        self.nav = Adw.NavigationView()
        # the test of the graphics cards: Transcribe starts it once the models
        # are there, the preferences run it again
        self.cards = CardTest(app, self.backend)
        self.cards.connect("changed", lambda *_: self.page_changed())
        self.transcribe = TranscribePage(self)
        self.record = RecordPage(self)
        self.meetings = MeetingsPage(self)
        self.nav.add(self._main_page())
        self.result = ResultPage(self)
        self.nav.connect("popped", lambda *_: self._view_changed())
        self.toasts.set_child(self.nav)
        if WINDOWS:
            self.set_child(self.toasts)     # the title bar is Windows' own
        else:
            self.set_content(self.toasts)

        # a recording dropped anywhere on the window is opened, as one chosen
        target = Gtk.DropTarget.new(Gio.File, Gdk.DragAction.COPY)
        target.connect("drop", self._dropped)
        self.add_controller(target)
        # Ctrl+O, as GNOME's apps open a file (gui/application.py sets the key)
        action = Gio.SimpleAction.new("open", None)
        action.connect("activate", lambda *_: self.choose_file())
        self.add_action(action)
        # the meters run while the Record page is on screen, and only then: not
        # with the window in the tray (unmapped) nor minimized (suspended: GTK
        # keeps a minimized window mapped, and its meters kept the microphone
        # open, measured 14/11/2026)
        self.views.connect("notify::visible-child-name", lambda *_: self._view_changed())
        self.connect("map", lambda *_: self._came_back())
        self.connect("unmap", lambda *_: self._went_away())
        self.connect("notify::suspended", lambda *_: self._came_back() if self.on_screen() else self._went_away())
        self.page_changed()

    def on_screen(self) -> bool:
        """The window can be seen: shown (not in the tray) and not minimized."""
        return bool(self.get_mapped()) and not self.is_suspended()

    def _view_changed(self) -> None:
        main = self.nav.get_visible_page() is self.nav.find_page("main")
        if main and not self.result.busy:
            self.result.release_name_draft()
        if main and self.views.get_visible_child_name() == "meetings":
            self.meetings.refresh(force=True)
        self.record.shown(self.on_screen() and main and self.views.get_visible_child_name() == "record")
        self.page_changed()

    def _went_away(self) -> None:
        """Out of sight, outside a recording: no sound device stays open (the
        meters, a voice being played)."""
        self.record.shown(False)
        self.result.stop()
        self.page_changed()

    def _came_back(self) -> None:
        self._view_changed()
        self.app.window_came_back()     # a check for updates, if the last one is old enough

    def _dropped(self, _target, file, _x, _y) -> bool:
        if file is None or not file.get_path():
            self.toast(_("Only a file on this computer can be transcribed."))
            return False
        self.open_path(file.get_path())
        return True

    # -- the frame -----------------------------------------------------------------

    def menu_button(self) -> Gtk.MenuButton:
        menu = Gio.Menu()
        section = Gio.Menu()
        if WINDOWS:
            section.append(_("Check for Updates…"), "app.check-updates")
        section.append(_("Models"), "app.models")
        section.append(_("Preferences"), "app.preferences")
        menu.append_section(None, section)
        menu.append_section(None, about_widgets.troubleshooting_menu(APP_NAME))
        button = Gtk.MenuButton(icon_name="open-menu-symbolic", menu_model=menu, primary=True,
                                tooltip_text=_("Main Menu"))
        if WINDOWS:
            # with the system's title bar the button is the last thing before
            # the window's edge: the menu's arrow would stand on the menu's
            # own rounded corner (and off it, with the window half off the
            # screen). No arrow, the menu's edge on the button's, and the
            # gap the arrow would have left between the two
            button.get_popover().set_has_arrow(False)
            button.get_popover().set_halign(Gtk.Align.END)
            button.get_popover().set_offset(0, SPACE_S)
        return button

    def _main_page(self) -> Adw.NavigationPage:
        view = self.toolbar_view = Adw.ToolbarView()
        self.models = ModelsPage(self)
        self.models_banner = Adw.Banner(use_markup=False, button_label=_("Models"), revealed=False)
        self.models_banner.connect("button-clicked", lambda *_: self.show_models())
        self.app.downloads.subscribe(self._models_changed)
        header = header_bar()
        self.views = Adw.ViewStack()
        self.views.add_titled_with_icon(self.record, "record", _("Record"), "media-record-symbolic")
        self.views.add_titled_with_icon(self.transcribe, "transcribe", _("Transcribe"), "document-edit-symbolic")
        self.meetings.view = self.views.add_titled_with_icon(
            self.meetings, "meetings", _("Meetings"), "folder-documents-symbolic")
        shortcuts = Gtk.ShortcutController()
        shortcuts.set_scope(Gtk.ShortcutScope.MANAGED)
        for index, name in enumerate(("record", "transcribe", "meetings"), 1):
            shortcuts.add_shortcut(Gtk.Shortcut.new(
                Gtk.ShortcutTrigger.parse_string(f"<Control>{index}"),
                Gtk.CallbackAction.new(lambda _widget, _args, target=name: self._select_view(target))))
        view.add_controller(shortcuts)
        self.open_button = Gtk.Button(icon_name="document-open-symbolic", tooltip_text=_("Open a Recording or Meeting…"))
        self.open_button.connect("clicked", lambda *_: self.choose_file())
        header.pack_start(self.open_button)
        header.pack_end(self.menu_button())
        view.add_top_bar(header)
        # a newer version: said here for as long as it is there, whatever
        # else announced it (a notification is gone in a few seconds)
        self.update_banner = update_widgets.update_banner(lambda: self._update_asked())
        self._update_asked = lambda: None
        self._update_version = ""
        view.add_top_bar(self.update_banner)
        view.add_top_bar(self.models_banner)
        view.set_content(self.views)
        self.switcher = Adw.ViewSwitcher(stack=self.views, policy=Adw.ViewSwitcherPolicy.WIDE)
        header.set_title_widget(self.switcher)
        self.switcher_bar = Adw.ViewSwitcherBar(stack=self.views)
        view.add_bottom_bar(self.switcher_bar)
        frame = Adw.BreakpointBin(child=view, width_request=360, height_request=480)
        narrow = Adw.Breakpoint.new(Adw.BreakpointCondition.parse("max-width: 550sp"))
        narrow.add_setter(self.switcher_bar, "reveal", True)
        narrow.add_setter(header, "title-widget", GObject.Value(Gtk.Widget))
        frame.add_breakpoint(narrow)
        return Adw.NavigationPage(child=frame, title=APP_NAME, tag="main")

    def show_models(self):
        if self.nav.find_page("models") is None:
            self.nav.add(self.models)
        self.nav.pop_to_tag("main")
        self.nav.push(self.models)

    def _select_view(self, name):
        self.views.set_visible_child_name(name)
        self.views.get_visible_child().child_focus(Gtk.DirectionType.TAB_FORWARD)
        return True

    def show_meetings(self):
        self.nav.pop_to_tag("main")
        self.views.set_visible_child_name("meetings")

    def show_record(self):
        self.nav.pop_to_tag("main")
        self.views.set_visible_child_name("record")

    def _models_changed(self, state):
        self.models_banner.set_title(_("Preparing Transcription") + " · " + progress_text(state))
        self.models_banner.set_revealed(self.app.downloads.busy or state.phase in ("paused", "error"))
        self.app.work_changed()

    def page_changed(self) -> None:
        """The header follows the current view, while meeting work is independent."""
        if self._closing or not hasattr(self, "open_button"):
            return
        state = self.transcribe.stack.get_visible_child_name()
        self.open_button.set_visible(state in ("models", "setup", "failed", "working") and
                                     self.views.get_visible_child_name() == "transcribe")
        drive_meeting_work(self.work, blocked=self.app.closing or self.app.installing or self.cards.running is not None,
                           changed=self.page_changed)
        self.app.work_changed()
        if self.app.window is self:
            self.meetings.refresh()

    def refresh_update_banner(self) -> None:
        self.update_banner.set_revealed(bool(self._update_version) and not self.record.busy
                                        and not self.transcribe.busy and not self.work.busy
                                        and not self.app.downloads.busy and not self.app.installing)

    def show_update(self, version: str, asked) -> None:
        """The banner of a newer version; asked() opens what it brings."""
        self._update_asked = asked
        self._update_version = version
        self.update_banner.set_title(update_widgets.update_title(APP_NAME, version))
        self.refresh_update_banner()

    def toast(self, text: str, *, folder: Path | None = None) -> None:
        toast = Adw.Toast(use_markup=False, title=text, timeout=5)
        if folder is not None:
            toast.set_button_label(_("Open Folder"))
            toast.connect("button-clicked", lambda *_: ui_open_path(self, str(folder)))
        self.toasts.add_toast(toast)

    def show_update_toast(self, version: str, asked) -> None:
        self.toasts.add_toast(update_widgets.update_toast(APP_NAME, version, asked))

    def settings_changed(self) -> None:
        """A preference changed: what the page shows from it, again."""
        self.transcribe.settings_changed()
        self.meetings.refresh()

    def show_error_log(self) -> None:
        """The file the app's errors go to (app/errorlog.py), with the
        default app for text; a toast when nothing went wrong yet."""
        about_widgets.open_error_log(self.app.paths, lambda path: ui_open_path(self, path), self.toast)

    # -- recordings --------------------------------------------------------------------

    def choose_file(self) -> None:
        if self.app.closing:
            return
        dialog = Gtk.FileDialog(title=_("Open a Recording or Meeting"), modal=True)
        media = Gtk.FileFilter(name=_("Recordings and saved meetings"))
        media.add_suffix("json")
        for kind in MEDIA_TYPES:
            media.add_mime_type(kind)
        for suffix in MEDIA_SUFFIXES:
            media.add_suffix(suffix)
        everything = Gtk.FileFilter(name=_("All files"))
        everything.add_pattern("*")
        filters = Gio.ListStore.new(Gtk.FileFilter)
        filters.append(media)
        filters.append(everything)
        dialog.set_filters(filters)
        dialog.set_default_filter(media)
        last = self.app.cfg.last_folder
        if last:
            dialog.set_initial_folder(Gio.File.new_for_path(last))

        dialog.open(self, None, file_dialog_done(self, "open_finish", self.open_path))

    def open_path(self, path: str, *, edit_trim=False) -> None:
        """A recording, from the dialog, a drop, the command line or a
        second launch: the choices for it, on the Transcribe page."""
        if self.app.closing:
            return
        if self.result.busy:
            self.toast(_("The meeting is being saved or has an unfinished edit."))
            return
        if self.nav.get_visible_page() is not self.nav.find_page("main"):
            self.nav.pop_to_tag("main")
        self.views.set_visible_child_name("transcribe")
        if path.lower().endswith(".json"):
            self._open_meeting(path)
        else:
            self.transcribe.open(path, edit_trim=edit_trim)
        self.page_changed()

    def _open_meeting(self, path: str) -> None:
        self.transcribe.cancel_inspection()
        reading = self.transcribe._reading

        def done(opened, error):
            if self._closing or reading != self.transcribe._reading:
                return
            if error is not None:
                report("opening a saved meeting", error)
                self.toast(str(error))
                return
            self.app.cfg.last_folder = str(opened[0].session.parent)
            self.app.save_config()
            self.show_result(*opened)

        run_in_thread(lambda: self.backend.open_session(path), done)

    def recorded(self, finished) -> None:
        """A recording made whole (app/recording.py, Finished): opened in
        Transcribe, with what the user should know about it."""
        for note in finished.notes:
            self.toast(note)
        if finished.pending:
            return
        if self.transcribe.busy:
            self.toast(_("Recording saved."), folder=finished.recording.parent)
            return
        self.open_path(str(finished.recording))

    def show_result(self, result, request) -> None:
        self.result.show(result, request)
        self.nav.push(self.result)
        self.page_changed()

    def new_transcription(self) -> None:
        self.nav.pop_to_tag("main")
        self.transcribe.clear()
        self.page_changed()

    # -- closing and the remembered size ----------------------------------------------

    def _on_close(self, *_args) -> bool:
        if self.app.exit_ready:
            return False
        if not self.app.closing and self.app.cfg.keep_running and self.app.background is not None:
            if self.app.background.hide():
                return True
        self.app.request_quit()
        return True

    def destroy(self) -> None:
        self._closing = True
        self.result.stop()
        # Win32's input method removes its message filter on focus-out. It
        # needs the editor's surface, which GTK tears down during destroy().
        self.set_focus(None)
        self.result.release_name_draft()
        super().destroy()

    def _restore_state(self) -> None:
        state = WindowState.load(self._state_file)
        if state is None:
            return
        self.set_default_size(state.width, state.height)
        if state.maximized:
            if WINDOWS:
                from . import winquirks
                winquirks.maximize_at_start(self)
            else:
                self.maximize()

    def save_state(self) -> bool:
        width, height = self.get_default_size()
        if WINDOWS:     # not the maximized size the workaround lends to GTK while maximized
            from . import winquirks
            width, height = winquirks.normal_size(self)
        state = WindowState(width, height, self.is_maximized())
        path = self._state_file

        def saved(_result, error):
            if error is not None:
                self.app._settings_error(error)

        run_in_thread(lambda: state.save(path), saved)
        return True
