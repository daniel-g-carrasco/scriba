"""The same recording timeline for choosing and showing an excerpt."""

from __future__ import annotations

import threading

import gi

gi.require_version("Gdk", "4.0")
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, GLib, Gtk  # noqa: E402

from scriba.app import waveform  # noqa: E402
from scriba.core.trim_range import Selection  # noqa: E402
from scriba.core.waveform import display_peaks  # noqa: E402
from scriba.data.timing import clock, trim_clock  # noqa: E402
from scriba.i18n import _  # noqa: E402

from .playback import StreamPlayback, prepare_audio  # noqa: E402
from .style_values import LINE_HAIR, SPACE_XS, SPACE_XXL, SPACE_XXXL, SPACE_XXS  # noqa: E402
from .ui import report, run_in_thread  # noqa: E402
from .waveform_view import EDGES, Waveform  # noqa: E402

CURSOR_UPDATE_MS = 40


def choose_trim(window, duration, interval, call, apply, *, source=None, offer_whole=False):
    dialog = Adw.AlertDialog(heading=_("Trim the Recording"))
    control = TrimRange(duration, interval, call, editable=True, source=source)
    dialog.set_extra_child(control)
    dialog.add_response("cancel", _("Cancel"))
    if offer_whole:
        dialog.add_response("whole", _("Keep All"))
    dialog.add_response("trim", _("Trim"))
    dialog.set_close_response("cancel")
    dialog.set_default_response("trim")
    control.validity = lambda valid: dialog.set_response_enabled("trim", valid)
    control.read_entries()
    dialog.set_response_appearance("trim", Adw.ResponseAppearance.SUGGESTED)

    def choose(_dialog, response):
        if response == "whole":
            apply((0, duration))
        elif response == "trim" and dialog.get_response_enabled("trim"):
            apply(control.selection.interval)

    dialog.connect("response", choose)
    dialog.present(window)


class TrimRange(Gtk.Box):
    def __init__(self, duration, interval, call=None, *, editable=False, source=None, muted=False):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=SPACE_XS, hexpand=True)
        self.selection = Selection(duration, *interval)
        self.editable, self.source, self.muted = editable, source, muted
        self._session = None
        self._source_info = None
        self._player = None
        self._request = None
        self._timer = None
        self._playing = False
        self._preparing = False
        self._waveform_ready = False
        names = {"start": _("Selection Start"), "end": _("Selection End"), "cursor": _("Playback Position")}
        self.waveform = Waveform(
            duration, interval, call or (), editable=editable, seek=self.seek if source is not None else None,
            move=self._move, labels=names, format_time=trim_clock, project_peaks=display_peaks, height=3 * SPACE_XXXL,
            handle_size=SPACE_XXL, stroke=LINE_HAIR, column_step=SPACE_XXS,
        )
        self.append(self.waveform)
        self.summary = Gtk.Label(css_classes=["caption", "dim-label"], wrap=True)
        self.append(self.summary)
        self.status = Gtk.Label(css_classes=["caption", "dim-label"], wrap=True, visible=False)
        self.append(self.status)
        if source is not None:
            actions = Gtk.Box(spacing=SPACE_XS, halign=Gtk.Align.CENTER)
            self.play_button = Gtk.Button()
            self.play_button.connect("clicked", self._toggle_play)
            actions.append(self.play_button)
            self.time = Gtk.Label(css_classes=["numeric"], label=clock(0))
            actions.append(self.time)
            self.append(actions)
            self._play_label()
            self.connect("map", self._open)
            self.connect("unmap", self._close)

        self.entries = {}
        self.validity = lambda valid: None
        self._updating = False
        self.validation = Gtk.Label(css_classes=["error"], wrap=True, visible=False)
        self.append(self.validation)
        if editable:
            self._inputs(names)
        self._display()

    def _inputs(self, names):
        shortcuts = Gtk.ShortcutController(scope=Gtk.ShortcutScope.MANAGED)
        self.add_controller(shortcuts)
        inputs = Gtk.Box(spacing=SPACE_XS, halign=Gtk.Align.CENTER)
        for edge, label, key in zip(EDGES, (_("Set Start"), _("Set End")), (Gdk.KEY_1, Gdk.KEY_2), strict=True):
            group = Gtk.Box(css_classes=["linked"])
            entry = self.entries[edge] = Gtk.Entry(width_chars=10, max_width_chars=13, activates_default=True, tooltip_text=names[edge])
            entry.update_property([Gtk.AccessibleProperty.LABEL], [names[edge]])
            entry.connect("changed", lambda *_: self.read_entries())
            group.append(entry)
            if self.source is not None:
                trigger = Gtk.KeyvalTrigger.new(key, Gdk.ModifierType.CONTROL_MASK)
                button = Gtk.Button(label=label)
                button.set_tooltip_text(f"{label} ({trigger.to_label(Gdk.Display.get_default())})")
                button.connect("clicked", self._mark, edge)
                shortcuts.add_shortcut(Gtk.Shortcut.new(
                    trigger, Gtk.CallbackAction.new(lambda _widget, _args, target=edge: self._mark(None, target)),
                ))
                group.append(button)
            inputs.append(group)
        self.append(inputs)

    def _display(self, *, update_fields=True):
        start, end = self.selection.interval
        self.waveform.set_interval((start, end))
        if update_fields:
            self._updating = True
            for edge, entry in self.entries.items():
                entry.set_text(trim_clock(getattr(self.selection, edge)))
                entry.remove_css_class("error")
            self._updating = False
            self.validation.set_visible(False)
            self.validity(True)
        self.summary.set_text(_("Keep {kept} of {total}").format(kept=trim_clock(end - start),
                                                               total=trim_clock(self.selection.duration)))

    def _move(self, edge, seconds):
        self.selection.move(edge, seconds)
        self._display()

    def _mark(self, _button, edge):
        if self.read_entries():
            self._move(edge, self.waveform.position)
        return True

    def read_entries(self) -> bool:
        if not self.editable or self._updating:
            return True
        invalid = self.selection.read(*(self.entries[edge].get_text() for edge in EDGES))
        for edge, entry in self.entries.items():
            if edge == invalid:
                entry.add_css_class("error")
            else:
                entry.remove_css_class("error")
        self.validity(invalid is None)
        self.validation.set_visible(invalid is not None)
        if invalid:
            label = _("Selection Start") if invalid == "start" else _("Selection End")
            self.validation.set_text(label + " · " + _("Use mm:ss.sss within the recording. End must follow start."))
            return False
        self._display(update_fields=False)
        return True

    def _message(self, text):
        self.status.set_text(text)
        self.status.set_visible(bool(text))

    def _open(self, _widget):
        session = self._session = threading.Event()
        if self._source_info is not None:
            if not self._waveform_ready:
                self._load_waveform(session)
            return

        def loaded(info, error):
            if session is not self._session:
                return
            if error is not None:
                self._waveform_error(error)
                return
            self._source_info = info
            self._load_waveform(session)

        self._message(_("Loading waveform…"))
        run_in_thread(lambda: waveform.source_info(self.source, session), loaded)

    def _load_waveform(self, session):
        self._message(_("Loading waveform…"))
        source = self._source_info

        def done(peaks, error):
            if session is not self._session:
                return
            if error is not None:
                self._waveform_error(error)
            else:
                self.waveform.set_peaks(peaks)
                self._waveform_ready = True
                if self.status.get_text() == _("Loading waveform…"):
                    self._message("")

        run_in_thread(lambda: waveform.envelope(source, self.selection.duration, session), done)

    def _waveform_error(self, error):
        report("reading waveform", error)
        self._message(_("The waveform could not be loaded."))

    def _close(self, _widget):
        self._session.set()
        self._session = None
        self._stop_player()

    def _stop_player(self):
        if self._request is not None:
            self._request.set()
            self._request = None
        if self._player is not None:
            player, self._player = self._player, None
            player.close()
            self._discard_stream(player.stream)
        self._clear_timer()
        self._playing = self._preparing = False
        self._play_label()

    def _clear_timer(self):
        if self._timer is not None:
            GLib.source_remove(self._timer)
            self._timer = None

    @staticmethod
    def _discard_stream(stream):
        run_in_thread(stream.close, lambda _result, error: error and report("closing trim audio", error))

    def seek(self, time):
        self._position(time)
        restart = self._playing or self._preparing
        if self._player is not None or self._request is not None:
            self._stop_player()
        if restart and self.waveform.position < self.selection.duration:
            self._start_stream()

    def _position(self, time):
        self.waveform.set_position(time)
        self.time.set_text(clock(self.waveform.position))

    def _play_label(self):
        label = _("Pause") if self._playing else _("Play")
        if self._preparing:
            label = _("Preparing audio…")
            self.play_button.set_child(Gtk.Spinner(spinning=True))
        else:
            icon = "media-playback-pause-symbolic" if self._playing else "media-playback-start-symbolic"
            self.play_button.set_icon_name(icon)
        self.play_button.set_tooltip_text(label)
        self.play_button.update_property([Gtk.AccessibleProperty.LABEL], [label])
        self.play_button.set_sensitive(not self._preparing)

    def _toggle_play(self, _button):
        if self._playing:
            self._player.pause()
            self._position(self._player.position())
            self._clear_timer()
            self._playing = False
            self._play_label()
        elif self._player is not None:
            self._play()
        else:
            if self.waveform.position >= self.selection.duration:
                self._position(0)
            self._start_stream()

    def _start_stream(self):
        start = self.waveform.position
        source = self._source_info or self.source
        request = self._request = threading.Event()
        self._preparing = True
        self._play_label()

        def work():
            prepare_audio()
            return waveform.listening_stream(source, start, self.selection.duration, request)

        def done(stream, error):
            if request is not self._request:
                if stream is not None:
                    self._discard_stream(stream)
                return
            self._request = None
            if error is not None:
                self._finished(error)
                return
            try:
                self._player = StreamPlayback(stream, self.muted, self._finished)
            except Exception as failure:  # no pipeline owns the decoder if construction fails
                self._discard_stream(stream)
                self._finished(failure)
                return
            self._play()

        run_in_thread(work, done)

    def _play(self):
        try:
            self._player.play()
        except RuntimeError as error:
            self._finished(error)
            return
        self._playing = True
        self._timer = GLib.timeout_add(CURSOR_UPDATE_MS, self._tick)
        self._play_label()

    def _tick(self):
        if self._player.started():
            self._position(self._player.position())
            if self._preparing:
                self._preparing = False
                self._play_label()
        return GLib.SOURCE_CONTINUE

    def _finished(self, error):
        self._stop_player()
        if error is None:
            self._position(self.selection.duration)
        else:
            report("playing trim audio", RuntimeError(error) if isinstance(error, str) else error)
            self._message(_("The audio could not be played."))
