"""The library of current and saved meetings."""

from __future__ import annotations

from gi.repository import Adw, Gdk, Gio, GLib, GObject, Gtk

from scriba.app import jobs, meetings, recovery
from scriba.core.meeting_state import State
from scriba.data.timing import clock
from scriba.i18n import _

from .style_values import SPACE_L, SPACE_XS
from .record import finishing_words
from .trim_range import choose_trim
from .ui import open_path, recordings_folder, report, run_in_thread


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


class _Entry(GObject.Object):
    def __init__(self, meeting):
        super().__init__()
        self.meeting = meeting


class MeetingsPage(Adw.Bin):
    def __init__(self, window):
        self._sections = [Gio.ListStore.new(_Entry), Gio.ListStore.new(_Entry)]
        groups = Gio.ListStore.new(Gio.ListStore)
        groups.splice(0, 0, self._sections)
        self.model = Gtk.FlattenListModel(model=groups)
        factory = Gtk.SignalListItemFactory()
        factory.connect("bind", self._bind)
        factory.connect("unbind", self._unbind)
        headers = Gtk.SignalListItemFactory()
        headers.connect("bind", self._header)
        self.listing = Gtk.ListView(model=Gtk.NoSelection(model=self.model), factory=factory,
                                    header_factory=headers, css_classes=["boxed-list"])
        self.listing.set_show_separators(True)
        self.listing.connect("activate", self._activated)
        keys = Gtk.EventControllerKey()
        keys.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        keys.connect("key-pressed", self._arrow)
        self.listing.add_controller(keys)
        clamp = Adw.ClampScrollable(child=self.listing, margin_start=SPACE_L, margin_end=SPACE_L)
        body = Gtk.ScrolledWindow(child=clamp, hscrollbar_policy=Gtk.PolicyType.NEVER)
        empty = Adw.StatusPage(title=_("No Meetings"), icon_name="folder-documents-symbolic")
        stack = Gtk.Stack()
        stack.add_named(empty, "empty")
        stack.add_named(body, "items")
        super().__init__(child=stack)
        self.window = window
        self.stack = stack
        self.items = []
        self._bound = {}
        self._scan = 0
        self.scanning = False
        self._observed = None
        self._errors = {}
        self._choices = []
        self._choice_source = 0
        self._postponing = set()
        self._latest_choice = None
        self._withdraw_choice = None
        self.view = None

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
            waiting = [item.transcription for item in items if item.state is State.TRANSCRIPTION_QUEUED]
            for entry in waiting:
                self.window.transcribe.resume_request(entry)
            if waiting:
                self.window.page_changed()

        run_in_thread(lambda: meetings.catalogue(root, state=self.window.work.lock_path.parent,
                                                 capture=capture, running=running,
                                                 waiting=waiting, previous_roots=roots), loaded)

    def _update_count(self, capture=None):
        count = sum(item.state.counts for item in self.items)
        if capture is not None and not any(item.folder == capture.journal.folder and item.state.counts
                                           for item in self.items):
            count += 1
        self.view.set_badge_number(count)
        self.listing.update_property([Gtk.AccessibleProperty.LABEL], [f"{_('Meetings')} · {_('In Progress')} {count}"])

    def _header(self, _factory, header):
        title = _("In Progress") if header.get_item().meeting.state.counts else _("Archive")
        header.set_child(Gtk.Label(label=title, xalign=0, margin_start=SPACE_L, css_classes=["heading"],
                                   accessible_role=Gtk.AccessibleRole.HEADING))

    def _activated(self, _listing, position):
        item = self.model.get_item(position).meeting
        if item.state.action is not None:
            self._activate(item)

    def _bind(self, _factory, cell):
        item = cell.get_item().meeting
        row, line, menu = self._row(item)
        self._bound[row] = (item, line, menu, cell)
        cell.set_activatable(item.state.action is not None)
        box = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE, accessible_role=Gtk.AccessibleRole.PRESENTATION)
        box.append(row)
        cell.set_child(box)

    def _unbind(self, _factory, cell):
        self._bound.pop(cell.get_child().get_row_at_index(0), None)
        cell.set_child(None)

    def _focus_position(self):
        focused = self.window.get_focus()
        if focused is not None and not focused.get_ancestor(Gtk.Popover):
            for row, (_item, _line, menu, cell) in self._bound.items():
                if focused is row or focused.is_ancestor(row):
                    return cell.get_position(), focused is menu or focused.is_ancestor(menu)
        return None, False

    @staticmethod
    def _focus_action(row, menu, on_menu):
        button = row.get_activatable_widget()
        (menu if on_menu or not button or not button.get_sensitive() else button).grab_focus()

    def _arrow(self, _controller, key, _code, state):
        if key not in (Gdk.KEY_Up, Gdk.KEY_Down) or state & Gtk.accelerator_get_default_mod_mask():
            return False
        current, on_menu = self._focus_position()
        if current is None:
            return False
        target = current + (1 if key == Gdk.KEY_Down else -1)
        if 0 <= target < self.model.get_n_items():
            self.listing.scroll_to(target, Gtk.ListScrollFlags.FOCUS, None)
            for row, (_item, _line, menu, cell) in self._bound.items():
                if cell.get_position() == target:
                    self._focus_action(row, menu, on_menu)
                    break
        return True

    def _replace(self, store, items):
        # Keep the unchanged ends in place, including the scroll anchor.
        first, old, new = 0, store.get_n_items(), len(items)
        if not self._errors:
            while first < min(old, new) and store.get_item(first).meeting == items[first]:
                first += 1
            while min(old, new) > first and store.get_item(old - 1).meeting == items[new - 1]:
                old -= 1
                new -= 1
        if first != old or first != new:
            store.splice(first, old - first, [_Entry(item) for item in items[first:new]])

    def show_items(self, items):
        if self.items and self.items == items and not self._errors:
            self._update_count()
            return
        current, on_menu = self._focus_position()
        restore = self.model.get_item(current).meeting.identity if current is not None else None
        self.items = items
        self._choices = [item for item in items if item.state is State.CHOICE]
        for store, active in zip(self._sections, (True, False), strict=True):
            self._replace(store, [item for item in items if item.state.counts == active])
        self.stack.set_visible_child_name("items" if items else "empty")
        if restore is not None:
            for row, (item, _line, menu, _cell) in self._bound.items():
                if item.identity == restore:
                    self._focus_action(row, menu, on_menu)
                    break
        self._update_count()
        if self._needs_tick() or any(item.journal and (
                item.journal.legacy_choice or item.journal.auto_finish) for item in items):
            if not self._choice_source:
                self._choice_source = GLib.timeout_add_seconds(1, self._tick_choices)
        else:
            self._show_latest(None)

    def _needs_tick(self):
        return self._choices or any(item.state in (State.REFINING, State.TRANSCRIBING) for item in self.items)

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
        row.update_property([Gtk.AccessibleProperty.LABEL], [row.get_title()])
        row.connect("notify::subtitle", lambda widget, _prop: widget.update_property(
            [Gtk.AccessibleProperty.DESCRIPTION], [widget.get_subtitle()]))
        row.update_property([Gtk.AccessibleProperty.DESCRIPTION], [row.get_subtitle()])
        row.add_prefix(Gtk.Image(icon_name=icon, css_classes=[css], accessible_role=Gtk.AccessibleRole.PRESENTATION))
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
            if action == "retry_transcription" and item.transcription.confirmation:
                text = _("Resume Transcription?")
            if action in ("recover", "choose") and journal.path in self._errors:
                text = _("Retry")
            button = Gtk.Button(label=text, valign=Gtk.Align.CENTER)
            button.connect("clicked", lambda *_: self._activate(item))
            button.update_property([Gtk.AccessibleProperty.LABEL], [f"{text} · {row.get_title()}"])
            row.add_suffix(button)
            row.set_activatable_widget(button)
            if action == "choose":
                proposal = item.journal.proposal
                self._choice_label(proposal, row, line, button)
            if item.state in (State.REFINING, State.TRANSCRIBING):
                self._progress_label(item, row, line)
        menu = Gtk.MenuButton(icon_name="view-more-symbolic", valign=Gtk.Align.CENTER,
                              css_classes=["flat"], tooltip_text=_("More Actions"))
        menu.update_property([Gtk.AccessibleProperty.LABEL], [_("More Actions") + " · " + row.get_title()])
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
        return row, line, menu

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
        for item in self._choices:
            if item.journal.path == self._latest_choice:
                self._choose(item.journal, item.journal.proposal)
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
        for row, (item, line, _menu, _cell) in self._bound.items():
            if item.state in (State.REFINING, State.TRANSCRIBING):
                self._progress_label(item, row, line)
            if item.state is State.CHOICE:
                journal = item.journal
                self._choice_label(journal.proposal, row, line, row.get_activatable_widget(),
                                   self._errors.get(journal.path, ""))
        for item in self._choices:
            journal = item.journal
            proposal = journal.proposal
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
            if self._needs_tick() or ready:
                return True
        self._choice_source = 0
        return False
