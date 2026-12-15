"""The library of current and saved meetings."""

from __future__ import annotations

from gi.repository import Adw, GLib, Gtk

from scriba.app import jobs, meetings, recovery
from scriba.core.meeting_state import State
from scriba.data.timing import clock
from scriba.i18n import _

from .style_values import SPACE_XS
from .record import finishing_words
from .trim_range import choose_trim
from .ui import escape, header_bar, open_path, recordings_folder, report, run_in_thread


def _status(state):
    return {
        State.RECORDING: (_("Recording in progress"), "media-record-symbolic", "accent"),
        State.FINISHING: (_("Finishing the Recording…"), "document-save-symbolic", "accent"),
        State.REFINING: (_("Finishing the Recording…"), "document-save-symbolic", "accent"),
        State.FINISH_QUEUED: (_("Finishing Queued"), "document-save-symbolic", "dim-label"),
        State.CHOICE: (_("Trim the Recording"), "dialog-warning-symbolic", "warning"),
        State.TRANSCRIPTION_QUEUED: (_("Transcription Queued"), "document-edit-symbolic", "dim-label"),
        State.TRANSCRIBING: (_("Transcribing"), "document-edit-symbolic", "accent"),
        State.TRANSCRIPTION_FAILED: (_("Could Not Transcribe"), "dialog-warning-symbolic", "error"),
        State.RECOVER: (_("Needs Finishing"), "document-save-symbolic", "warning"),
        State.UNAVAILABLE: (_("Unavailable"), "dialog-warning-symbolic", "warning"),
        State.READY: (_("Ready to Transcribe"), "document-edit-symbolic", "dim-label"),
        State.TRANSCRIBED: (_("Transcript Ready"), "object-select-symbolic", "success"),
    }[state]


class MeetingsPage(Adw.NavigationPage):
    def __init__(self, window):
        body = Adw.PreferencesPage()
        active = Adw.PreferencesGroup(title=escape(_("In Progress")), visible=False)
        archive = Adw.PreferencesGroup(title=escape(_("Archive")), visible=False)
        body.add(active)
        body.add(archive)
        empty = Adw.StatusPage(title=_("No Meetings"), icon_name="folder-documents-symbolic")
        stack = Gtk.Stack()
        stack.add_named(empty, "empty")
        stack.add_named(body, "items")
        frame = Adw.ToolbarView(content=stack)
        frame.add_top_bar(header_bar())
        super().__init__(child=frame, title=_("Meetings"), tag="meetings")
        self.window = window
        self.active = active
        self.archive = archive
        self.stack = stack
        self.items = []
        self.rows = []
        self._scan = 0
        self.scanning = False
        self._observed = None
        self._errors = {}
        self._choice_rows = []
        self._progress_rows = []
        self._choice_source = 0
        self._postponing = set()
        self._latest_choice = None
        self._withdraw_choice = None
        self.button = Gtk.Button(label=_("Meetings"))
        self.button.connect("clicked", lambda *_: window.show_meetings())

    def refresh(self, *, force=False):
        root = recordings_folder(self.window.app.cfg)
        capture = self.window.record.meeting_capture
        work = self.window.work
        running, waiting = work.active, tuple(work.waiting)
        roots = tuple(self.window.app.cfg.queue_roots)
        observed = (root, capture, running, waiting, roots)
        if self.window.app.closing or self.window._closing or (not force and observed == self._observed):
            return
        self._observed = observed
        self._scan += 1
        self._update_count(capture)
        if not self.scanning:
            self._read_catalogue()

    def _read_catalogue(self):
        root, capture, running, waiting, roots = self._observed
        scan = self._scan
        self.scanning = True
        def loaded(items, error):
            self.scanning = False
            if self.window.app.closing or self.window._closing:
                return
            if scan != self._scan:
                self._read_catalogue()
                return
            if error is not None:
                report("reading meetings", error)
                self.window.toast(_("The meetings could not be read."))
                return
            self.show_items(items)
            waiting = sorted((item.transcription for item in items if item.state is State.TRANSCRIPTION_QUEUED),
                             key=lambda task: (task.order, task.id))
            for entry in waiting:
                self.window.transcribe.resume_request(entry)
            if waiting:
                self.window.page_changed()

        run_in_thread(lambda: meetings.catalogue(root, capture=capture, running=running,
                                                 waiting=waiting, previous_roots=roots), loaded)

    def _update_count(self, capture=None):
        count = sum(item.state.counts for item in self.items)
        if capture is not None and not any(item.folder == capture.journal.folder and item.state.counts
                                           for item in self.items):
            count += 1
        self.button.set_label(_("Meetings ({count})").format(count=count) if count else _("Meetings"))

    def show_items(self, items):
        self.items = items
        for group, row in self.rows:
            group.remove(row)
        self.rows.clear()
        self._choice_rows.clear()
        self._progress_rows.clear()
        for item in items:
            group = self.active if item.state.counts else self.archive
            row = self._row(item)
            group.add(row)
            self.rows.append((group, row))
        for group in (self.active, self.archive):
            group.set_visible(any(parent is group for parent, _row in self.rows))
        self.stack.set_visible_child_name("items" if items else "empty")
        self._update_count()
        if self._choice_rows or self._progress_rows or any(item.journal and (
                item.journal.legacy_choice or item.journal.auto_finish) for item in items):
            if not self._choice_source:
                self._choice_source = GLib.timeout_add_seconds(1, self._tick_choices)
        else:
            self._show_latest(None)

    def _row(self, item):
        label, icon, css = _status(item.state)
        journal = item.journal
        detail = ""
        if journal is not None:
            detail = self._errors.get(journal.path) or journal.problem
            if not detail and journal.orphan:
                detail = _("Some track details may be missing.")
            if journal.path in self._errors:
                css = "error"
        if item.transcription is not None and item.transcription.problem:
            detail = item.transcription.problem
        elif item.position:
            detail = _("Position {position}").format(position=item.position)
        date = f"{item.date:%d/%m/%Y %H:%M}"
        line = f"{date} · {label}" if item.title else label
        row = Adw.ActionRow(use_markup=False, title=item.title or date, subtitle=f"{line}\n{detail}" if detail else line)
        row.add_prefix(Gtk.Image(icon_name=icon, css_classes=[css]))
        action = item.state.action
        if action is not None:
            text = {
                "record": _("Go to Record"),
                "recover": _("Finish Recording"),
                "choose": _("Choose Trim"),
                "postpone": _("Postpone"),
                "discard": _("Remove from Queue"),
                "retry_transcription": _("Retry"),
                "transcribe": _("Transcribe"),
                "transcript": _("Open Transcript"),
            }[action]
            if action in ("recover", "choose") and journal.path in self._errors:
                text = _("Retry")
            button = Gtk.Button(label=text, valign=Gtk.Align.CENTER)
            button.connect("clicked", lambda *_: self._activate(item))
            row.add_suffix(button)
            if action == "choose":
                proposal = item.journal.proposal
                self._choice_rows.append((item, proposal, row, line, button))
                self._choice_label(proposal, row, line, button)
            if item.state in (State.REFINING, State.TRANSCRIBING):
                self._progress_rows.append((item, row, line))
                self._progress_label(item, row, line)
        menu = Gtk.MenuButton(icon_name="view-more-symbolic", valign=Gtk.Align.CENTER,
                              css_classes=["flat"], tooltip_text=_("More Actions"))
        popover = Gtk.Popover()
        options = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=SPACE_XS)
        actions = [(_("Open Folder"), lambda: open_path(self.window, str(item.folder)))]
        if item.state is State.TRANSCRIPTION_FAILED:
            actions.append((_("Remove from Queue"), lambda: self.window.transcribe.discard_request(item.transcription)))
        if item.source is not None and not item.state.counts:
            actions.append((_("Edit Trim…"), lambda: self.window.open_path(str(item.source), edit_trim=True)))
        for label, callback in actions:
            option = Gtk.Button(label=label, css_classes=["flat"])
            option.connect("clicked", lambda _button, run=callback: (popover.popdown(), run()))
            options.append(option)
        popover.set_child(options)
        menu.set_popover(popover)
        row.add_suffix(menu)
        return row

    def failed(self, journal, message):
        self._errors[journal.path] = message

    def _activate(self, item):
        action = item.state.action
        if action == "record":
            self.window.show_record()
        elif action == "recover":
            self._errors.pop(item.journal.path, None)
            self.window.record.resume_saving(item.journal, open_result=False)
        elif action == "choose":
            self._choose(item.journal, item.journal.proposal)
        elif action in ("transcribe", "transcript"):
            self.window.open_path(str(item.path if action == "transcript" else item.source))
        elif action == "postpone":
            self._postpone(item)
        elif action == "discard":
            self.window.transcribe.discard_request(item.transcription)
        elif action == "retry_transcription":
            self.window.transcribe.retry_request(item.transcription)

    def _postpone(self, item):
        journal = item.journal
        if not self.window.work.postpone(item.work):
            return
        self._postponing.add(journal.meeting_id)

        def done(_result, error):
            self._postponing.discard(journal.meeting_id)
            if error is not None:
                report("postponing finishing", error)
                self.failed(journal, str(error))
                self.window.toast(str(error))
            self.refresh(force=True)

        run_in_thread(journal.postpone, done)
        self.window.page_changed()

    def offer_choice(self, journal, proposal, *, visible):
        self._show_latest(None)
        self._latest_choice = journal.path
        self._show_latest(proposal)
        if not visible:
            def notified(only_call):
                interval = proposal.interval if only_call else (0, proposal.duration)
                GLib.idle_add(self._answer, journal, proposal, interval)

            self._withdraw_choice = self.window.app.notify_recording_choice(_("Trim the Recording"), notified)

    def _show_latest(self, proposal):
        banner = self.window.record.proposal_banner
        available = proposal is not None and proposal.selection() is None
        banner.set_revealed(available)
        if available:
            banner.set_title(self._countdown(proposal))
        elif proposal is None and self._withdraw_choice is not None:
            self._withdraw_choice()
            self._withdraw_choice = None

    def choose_latest(self):
        for item, proposal, _row, _line, _button in self._choice_rows:
            if item.journal.path == self._latest_choice:
                self._choose(item.journal, proposal)
                return

    def _choose(self, journal, proposal):
        if proposal is None:
            return
        if proposal.selection() is None:
            choose_trim(self.window, proposal.duration, proposal.interval, proposal.call,
                        lambda interval: self._answer(journal, proposal, interval),
                        source=lambda: journal.joined_media(journal.read()), offer_whole=True)
        elif journal.path in self._errors:
            self._errors.pop(journal.path)
            self.window.record.resume_saving(journal, open_result=False)

    def _answer(self, journal, proposal, interval):
        if self.window.app.closing:
            return

        def answered(accepted, error):
            if error is not None:
                report("saving trim choice", error)
                self.window.toast(str(error))
            elif not accepted:
                self.window.toast(_("The trim choice has expired."))
            self.refresh(force=True)

        run_in_thread(lambda: recovery.answer_choice(journal, proposal, interval), answered)

    @staticmethod
    def _countdown(proposal):
        return _("Automatic trim in {time}").format(time=clock(proposal.left()))

    def _choice_label(self, proposal, row, line, button, problem=""):
        waiting = proposal.selection() is None
        detail = problem or (self._countdown(proposal) if waiting else _("Finishing the Recording…"))
        row.set_subtitle(f"{line}\n{detail}")
        button.set_sensitive(waiting or bool(problem))

    @staticmethod
    def _progress_label(item, row, line):
        if item.work.estimate is not None:
            step = item.work.estimate.snapshot()
            detail = f"{finishing_words(step.step)} · {step.fraction:.0%}" if step.step else ""
        else:
            progress = item.work.progress
            stage = progress.snapshot()["stage"]
            detail = f"{jobs.stage_names().get(stage, stage)} · {progress.overall():.0%}" if stage else ""
        row.set_subtitle(f"{line}\n{detail}" if detail else line)

    def _tick_choices(self):
        latest = None
        ready = []
        for item, row, line in self._progress_rows:
            self._progress_label(item, row, line)
        for item, proposal, row, line, button in self._choice_rows:
            journal = item.journal
            self._choice_label(proposal, row, line, button, self._errors.get(journal.path, ""))
            if journal.path == self._latest_choice:
                latest = proposal
            if proposal.selection() is not None:
                ready.append(journal)
        ready.extend(item.journal for item in reversed(self.items)
                     if item.work is None and item.capture is None and item.journal and not item.journal.problem
                     and (item.journal.legacy_choice or item.journal.auto_finish and item.journal.proposal is None))
        self._show_latest(latest)
        if not self.window.app.closing and not self.window._closing:
            for journal in ready:
                if journal.path not in self._errors and journal.meeting_id not in self._postponing:
                    self.window.record.resume_saving(journal, open_result=False)
            if self._choice_rows or self._progress_rows or ready:
                return True
        self._choice_source = 0
        return False
