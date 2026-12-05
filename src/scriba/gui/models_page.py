"""The single models page; transfers belong to app.downloads, never to a widget."""

from __future__ import annotations

from urllib.parse import urlsplit

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gio, Gtk  # noqa: E402

from scriba.app import custom_models, models  # noqa: E402
from scriba.i18n import _  # noqa: E402

from .style_values import SPACE_L, SPACE_XS  # noqa: E402
from .ui import escape, file_dialog_done, header_bar, report, run_in_thread  # noqa: E402

SITES = {"huggingface.co": "Hugging Face", "raw.githubusercontent.com": "GitHub"}


def site_of(model):
    host = urlsplit(model.url).hostname or ""
    return SITES.get(host, host)


def progress_text(state):
    phases = {"idle": _("Preparing Transcription"), "connecting": _("Connecting…"),
              "downloading": _("Downloading…"), "checking": _("Checking Downloaded Data…"),
              "verifying": _("Checking the Model…"), "paused": _("Downloads Paused"),
              "stopping": _("Stopping…"), "error": _("Download Failed"), "ready": _("Models Ready")}
    text = phases.get(state.phase, state.phase)
    if state.total and state.phase not in ("ready", "idle"):
        text += " · " + _("{done} of {total}").format(done=models.megabytes(state.done),
                                                       total=models.megabytes(state.total))
    return text


class ModelsPage(Adw.NavigationPage):
    def __init__(self, window):
        super().__init__(title=_("Models"), tag="models")
        self.window, self.backend = window, window.backend
        self.downloads = window.app.downloads
        view = Adw.ToolbarView()
        header = header_bar()
        header.pack_end(window.menu_button())
        view.add_top_bar(header)
        page = Adw.PreferencesPage()
        group = Adw.PreferencesGroup(title=escape(_("Preparing Transcription")), description=escape(_(
            "These models are needed to transcribe speech. You can record immediately while they download. "
            "Files are checked before use and stay on this computer.")))
        # A group's own box puts no space between widgets that are not rows:
        # the bar, the error and the buttons get it from a box of their own
        # (the button touched the bar: 13/11/2026)
        status = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=SPACE_L, margin_top=SPACE_XS)
        group.add(status)
        self.progress = Gtk.ProgressBar(show_text=True)
        status.append(self.progress)
        self.error = Gtk.Label(wrap=True, visible=False, css_classes=["error"])
        status.append(self.error)
        buttons = Gtk.Box(spacing=SPACE_L, halign=Gtk.Align.CENTER)
        self.cancel_button = Gtk.Button(label=_("Pause Downloads"))
        self.cancel_button.connect("clicked", lambda *_: self.downloads.pause())
        self.download_button = Gtk.Button(label=_("Resume"), css_classes=["suggested-action"])
        self.download_button.connect("clicked", lambda *_: self.download())
        buttons.append(self.cancel_button)
        buttons.append(self.download_button)
        status.append(buttons)
        page.add(group)
        self.rows = {}
        base = Adw.PreferencesGroup(title=escape(_("Required for Transcription")))
        for model in self.downloads.required:
            base.add(self._row(model))
        page.add(base)
        optional = Adw.PreferencesGroup(title=escape(_("Precise Quality, Optional")), description=escape(_(
            "A larger, slower model. Download it only if you want to choose Precise for a transcription.")))
        row = self._row(models.WHISPER_LARGE)
        self.precise_button = Gtk.Button(label=_("Download"), valign=Gtk.Align.CENTER)
        self.precise_button.connect("clicked", lambda *_: self.download_precise())
        row.add_suffix(self.precise_button)
        optional.add(row)
        page.add(optional)
        self.custom_group = Adw.PreferencesGroup(title=escape(_("Your Whisper Models")), description=escape(_(
            "A whisper model of your own, for example one trained for Italian or for your field, in whisper.cpp's "
            "ggml format (.bin). It is checked before every transcription: if it cannot be used, Fast takes "
            "its place and the result says why.")))
        self.custom_rows: dict[str, Adw.ExpanderRow] = {}
        self.custom_icons: dict[str, Gtk.Image] = {}            # a warning, added when the model cannot be used
        self.custom_buttons: dict[str, Gtk.Button] = {}         # Download, for one from Hugging Face not there
        # (there, what it is or why not, usable) of each, read in a thread:
        # the window never looks at their files itself (a share may hang)
        self.custom_looks: dict[str, tuple[bool, str, bool]] = {}
        self._download_phase = ""
        self.add_file_row = Adw.ButtonRow(use_markup=False, title=_("Add a File…"), start_icon_name="list-add-symbolic")
        self.add_file_row.connect("activated", lambda *_: self._choose_custom_file())
        self.custom_group.add(self.add_file_row)
        self.add_online_row = Adw.ButtonRow(use_markup=False, title=_("Add from Hugging Face…"),
                                            start_icon_name="folder-download-symbolic")
        self.add_online_row.connect("activated", lambda *_: self._ask_hugging_face())
        self.custom_group.add(self.add_online_row)
        page.add(self.custom_group)
        view.set_content(page)
        self.set_child(view)
        self._custom_token = None
        self._show_custom()
        self._unsubscribe = self.downloads.subscribe(self.refresh)
        self.refresh(self.downloads.state)

    def _row(self, model):
        row = Adw.ExpanderRow(use_markup=False, title=models.purpose(model))
        details = Adw.ActionRow(use_markup=False, title=_("Source and Licence"), subtitle=f"{site_of(model)} · {model.licence}\n{model.publisher}\n{model.page}", subtitle_lines=0)
        row.add_row(details)
        row.add_row(Adw.ActionRow(use_markup=False, title=_("File"), subtitle=str(self.backend.models_dir / model.filename),
                                  subtitle_lines=0))
        self.rows[model.key] = row
        return row

    def refresh(self, state=None):
        state = self.downloads.state if state is None else state
        queued = self.downloads.queued_keys
        for model in (*self.downloads.required, models.WHISPER_LARGE):
            present = self.backend.has(model)
            status = _("Downloaded") if present else (_("Queued") if model.key in queued else _("Not Downloaded"))
            if state.model_key == model.key and self.downloads.busy:
                status = progress_text(state)
            self.rows[model.key].set_subtitle(models.megabytes(model.size) + " · " + status)
        self.progress.set_text(progress_text(state))
        self.progress.set_fraction(min(1.0, state.done / state.total) if state.total else 0)
        self.progress.set_visible(self.downloads.busy or state.phase in ("paused", "error", "ready"))
        self.error.set_label(state.error)
        self.error.set_visible(bool(state.error))
        self.cancel_button.set_visible(self.downloads.busy)
        self.cancel_button.set_sensitive(state.phase != "stopping")
        self.download_button.set_visible(not self.downloads.busy and state.phase in ("paused", "error", "idle"))
        self.download_button.set_label(_("Try Again") if state.phase == "error" else _("Resume"))
        self.precise_button.set_visible(not self.backend.has(models.WHISPER_LARGE))
        self.precise_button.set_sensitive(models.WHISPER_LARGE.key not in queued)
        self.precise_button.set_label(_("Queued") if models.WHISPER_LARGE.key in queued else _("Download"))
        for custom in custom_models.entries(self.window.app.cfg.custom_models):
            self._show_custom_state(custom, state, queued)
        if state.phase != self._download_phase:
            if state.phase in ("ready", "error", "paused", "idle") and self.custom_rows:
                self._read_custom_states()      # a download has just ended: a file may be there now
            self._download_phase = state.phase

    def download(self):
        if self.downloads.state.phase in ("paused", "error"):
            self.downloads.resume()
        else:
            self.downloads.start_required()

    def download_precise(self):
        self.downloads.download(models.WHISPER_LARGE)

    # -- the user's own models ------------------------------------------------------

    def _show_custom(self):
        """A row for each model of the user's, above the buttons that add one;
        what each is, or why it cannot be used, read in a thread."""
        for row in self.custom_rows.values():
            self.custom_group.remove(row)
        self.custom_rows, self.custom_icons, self.custom_buttons = {}, {}, {}
        for custom in custom_models.entries(self.window.app.cfg.custom_models):
            row = Adw.ExpanderRow(use_markup=False, title=custom.name, subtitle_lines=3)
            name = Adw.EntryRow(use_markup=False, title=_("Name Shown"), text=custom.name, show_apply_button=True)
            name.connect("apply", lambda entry, key=custom.id: self._rename_custom(key, entry.get_text()))
            row.add_row(name)
            source = (f"Hugging Face · {custom.licence or _('licence not declared')}\n{custom.repository}\n"
                      f"{custom.url}") if custom.downloaded else _("A file on this computer")
            row.add_row(Adw.ActionRow(use_markup=False, title=_("Source and Licence"), subtitle=source,
                                      subtitle_lines=0))
            row.add_row(Adw.ActionRow(use_markup=False, title=_("File"), subtitle=custom.path, subtitle_lines=0))
            if custom.downloaded:
                button = Gtk.Button(label=_("Download"), valign=Gtk.Align.CENTER, visible=False)
                button.connect("clicked", lambda _b, c=custom: self.downloads.download(c.as_model()))
                row.add_suffix(button)
                self.custom_buttons[custom.id] = button
            remove = Gtk.Button(icon_name="user-trash-symbolic", tooltip_text=_("Remove…"),
                                valign=Gtk.Align.CENTER, css_classes=["flat"])
            remove.connect("clicked", lambda _b, c=custom: self._confirm_removal(c))
            row.add_suffix(remove)
            self.custom_group.remove(self.add_file_row)         # the rows above the buttons
            self.custom_group.remove(self.add_online_row)
            self.custom_group.add(row)
            self.custom_group.add(self.add_file_row)
            self.custom_group.add(self.add_online_row)
            self.custom_rows[custom.id] = row
        self._read_custom_states()

    def _read_custom_states(self):
        entries = custom_models.entries(self.window.app.cfg.custom_models)
        self._custom_token = token = object()

        def read():
            return {custom.id: custom_models.look(custom) for custom in entries}

        def done(found, error):
            if token is not self._custom_token:
                return
            self._custom_token = None
            if error is not None:
                report("reading the custom whisper models", error)
                found = {custom.id: (True, _("The model could not be checked: {error}").format(error=error), False)
                         for custom in entries}
            self.custom_looks = found
            for key, (there, _text, good) in found.items():
                self._warn(key, there and not good)
            self.refresh()
        run_in_thread(read, done)

    def _warn(self, key, shown):
        """The warning before a model's name, added the first time it is
        needed: a prefix hidden still takes its place, and the name would
        not start where the catalogue's do."""
        row = self.custom_rows.get(key)
        if row is None:
            return
        if shown and key not in self.custom_icons:
            self.custom_icons[key] = Gtk.Image(icon_name="dialog-warning-symbolic", css_classes=["warning"])
            row.add_prefix(self.custom_icons[key])
        if key in self.custom_icons:
            self.custom_icons[key].set_visible(shown)

    def _show_custom_state(self, custom, state, queued):
        row = self.custom_rows.get(custom.id)
        if row is None:
            return
        looked = self.custom_looks.get(custom.id)
        present = looked is not None and looked[0]
        if state.model_key == custom.id and self.downloads.busy:
            text = progress_text(state)
        elif looked is None:
            text = _("Checking the Model…")
        elif present:
            text = looked[1]
        else:
            text = _("Queued") if custom.id in queued else (_("Not Downloaded") if custom.downloaded
                                                              else _("The file is not there any more."))
        row.set_subtitle(models.megabytes(custom.size) + " · " + text)
        button = self.custom_buttons.get(custom.id)
        if button is not None:
            button.set_visible(looked is not None and not present and custom.id not in queued
                               and not (state.model_key == custom.id and self.downloads.busy))

    def _custom_added(self, custom, error):
        self.add_file_row.set_sensitive(True)
        self.add_online_row.set_sensitive(True)
        if error is not None:
            if not isinstance(error, custom_models.Unusable):
                report("adding a custom whisper model", error)
            self.window.toast(str(error))
            return
        cfg = self.window.app.cfg
        custom_models.add(cfg, custom)
        self.window.app.save_config()
        self.window.settings_changed()
        self._show_custom()
        if custom.downloaded:
            self.downloads.download(custom.as_model())      # the queue leaves out a file that is there
        self.window.toast(_("“{name}” added: it is the quality chosen for the next transcriptions.").format(
            name=custom.name))

    def _choose_custom_file(self):
        dialog = Gtk.FileDialog(title=_("Add a Whisper Model"), modal=True)
        ggml = Gtk.FileFilter(name=_("Whisper models (ggml)"))
        ggml.add_suffix("bin")
        everything = Gtk.FileFilter(name=_("All files"))
        everything.add_pattern("*")
        filters = Gio.ListStore.new(Gtk.FileFilter)
        filters.append(ggml)
        filters.append(everything)
        dialog.set_filters(filters)
        dialog.set_default_filter(ggml)
        dialog.open(self.get_native() or self.window, None, file_dialog_done(self.window, "open_finish", self._add_file))

    def _add_file(self, path):
        self.add_file_row.set_sensitive(False)
        self.window.toast(_("Checking the Model…"))
        run_in_thread(lambda: custom_models.from_file(path), self._custom_added)

    def _ask_hugging_face(self):
        dialog = Adw.AlertDialog(heading=_("Add from Hugging Face"), body=_(
            "The file of a whisper model in ggml format, as owner/repository/file.bin or as its address. It is "
            "checked before it is downloaded."))
        dialog.add_response("cancel", _("Cancel"))
        dialog.add_response("add", _("Add"))
        dialog.set_default_response("add")
        dialog.set_close_response("cancel")
        dialog.set_response_appearance("add", Adw.ResponseAppearance.SUGGESTED)
        dialog.set_response_enabled("add", False)
        entry = Adw.EntryRow(title=_("File on Hugging Face"), use_markup=False, activates_default=True)
        entry.connect("changed", lambda e: dialog.set_response_enabled("add", bool(e.get_text().strip())))
        box = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE, css_classes=["boxed-list"])
        box.append(entry)
        dialog.set_extra_child(box)
        dialog.set_focus(entry)

        def answered(_dialog, response):
            text = entry.get_text().strip()
            if response != "add" or not text:
                return
            self.add_online_row.set_sensitive(False)
            folder = self.backend.models_dir
            run_in_thread(lambda: custom_models.resolve(text, folder), self._custom_added)
        dialog.connect("response", answered)
        dialog.present(self.window)

    def _rename_custom(self, key, name):
        cfg = self.window.app.cfg
        if custom_models.rename(cfg, key, name):
            self.window.app.save_config()
            self.window.settings_changed()
            row = self.custom_rows.get(key)
            if row is not None:
                row.set_title(custom_models.find(cfg.custom_models, key).name)

    def _confirm_removal(self, custom):
        body = (_("The file downloaded is deleted too ({size}).").format(size=models.megabytes(custom.size))
                if custom.downloaded else _("The file stays where it is: Scriba only stops offering it."))
        dialog = Adw.AlertDialog(heading=_("Remove “{name}”?").format(name=custom.name), body=body)
        dialog.add_response("cancel", _("Cancel"))
        dialog.add_response("remove", _("Remove"))
        dialog.set_close_response("cancel")
        dialog.set_response_appearance("remove", Adw.ResponseAppearance.DESTRUCTIVE)

        def answered(_dialog, response):
            if response != "remove":
                return
            cfg = self.window.app.cfg
            if custom_models.remove(cfg, custom.id) is None:
                return
            self.window.app.save_config()
            self.window.settings_changed()
            self._show_custom()
            stopped = self.downloads.forget(custom.id)
            if custom.downloaded:
                folder = self.backend.models_dir
                run_in_thread(lambda: custom_models.delete_download(custom, folder, stopped), deleted)

        def deleted(_result, error):
            if error is not None:
                report("deleting a custom whisper model", error)
                self.window.toast(_("The file could not be deleted: {error}").format(error=error))
        dialog.connect("response", answered)
        dialog.present(self.window)

    def close(self):
        self._unsubscribe()
