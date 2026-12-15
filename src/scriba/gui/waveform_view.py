# SPDX-License-Identifier: GPL-3.0-or-later
"""GTK waveform with an editable interval and an independent playback cursor."""

from __future__ import annotations

import gi

gi.require_version("Gdk", "4.0")
gi.require_version("Gtk", "4.0")
from gi.repository import Gdk, Gtk  # noqa: E402

EDGES = ("start", "end")


class _Cursor(Gtk.DrawingArea):
    __gtype_name__ = "WaveformCursor"


_Cursor.set_accessible_role(Gtk.AccessibleRole.SLIDER)


class Waveform(Gtk.Overlay):
    def __init__(self, duration, interval, markers, *, editable, seek, move, labels,
                 format_time, project_peaks, height, handle_size, stroke, column_step):
        super().__init__(hexpand=True, css_classes=["waveform"])
        self.set_direction(Gtk.TextDirection.LTR)
        self.duration, self.interval, self.markers = float(duration), interval, markers
        self.seek, self.move, self.format_time = seek, move, format_time
        self.project_peaks = project_peaks
        self.handle_size, self.stroke, self.column_step = handle_size, stroke, column_step
        self.pad = handle_size / 2
        self.position = 0.0
        self.peaks, self._columns = (), ()
        self._width, self._height = 0, 0
        self._drag_edge = None
        self.area = _Cursor(content_height=height, focusable=seek is not None, hexpand=True)
        self.area.set_draw_func(self._draw)
        self.area.connect("resize", self._resized)
        self.set_child(self.area)
        self.fixed = Gtk.Fixed()
        self.add_overlay(self.fixed)
        self.palette = {}
        for role in ("included", "excluded"):
            item = self.palette[role] = Gtk.Box(css_classes=[f"waveform-{role}"], can_target=False)
            self.fixed.put(item, 0, 0)
        self.handles = {}
        if editable:
            for edge in EDGES:
                knob = self.handles[edge] = Gtk.Button(css_classes=["waveform-handle"], tooltip_text=labels[edge])
                knob.set_size_request(handle_size, handle_size)
                knob.update_property([Gtk.AccessibleProperty.LABEL], [labels[edge]])
                self._keys(knob, edge)
                self.fixed.put(knob, 0, 0)
            drag = Gtk.GestureDrag(button=1, propagation_phase=Gtk.PropagationPhase.CAPTURE)
            drag.connect("drag-begin", self._begin)
            drag.connect("drag-update", self._drag)
            self.add_controller(drag)
        if seek is not None:
            self.area.update_property(
                [Gtk.AccessibleProperty.LABEL, Gtk.AccessibleProperty.VALUE_MIN, Gtk.AccessibleProperty.VALUE_MAX],
                [labels["cursor"], 0.0, self.duration],
            )
            click = Gtk.GestureClick(button=1)
            click.connect("pressed", self._click)
            self.add_controller(click)
            self._keys(self.area, "cursor")
        self.set_interval(interval)
        self.set_position(0.0)

    @property
    def _length(self):
        return max(1, self._width - self.handle_size)

    def _x(self, seconds):
        return self.pad + seconds * self._length / self.duration if self.duration else self.pad

    def _time(self, x):
        return min(self.duration, max(0.0, (x - self.pad) * self.duration / self._length))

    def _resized(self, _area, width, height):
        self._width, self._height = width, height
        self._layout()
        self._project()

    def _layout(self):
        for edge, seconds in zip(EDGES, self.interval, strict=True):
            if knob := self.handles.get(edge):
                self.fixed.move(knob, self._x(seconds) - self.pad,
                                0 if edge == "start" else self._height - self.handle_size)
        self.area.queue_draw()

    def set_interval(self, interval):
        self.interval = interval
        for edge, time in zip(EDGES, interval, strict=True):
            if knob := self.handles.get(edge):
                knob.update_property([Gtk.AccessibleProperty.DESCRIPTION], [self.format_time(time)])
        self._layout()

    def set_position(self, seconds):
        self.position = min(self.duration, max(0.0, float(seconds)))
        if self.seek is not None:
            self.area.update_property(
                [Gtk.AccessibleProperty.VALUE_NOW, Gtk.AccessibleProperty.VALUE_TEXT],
                [self.position, self.format_time(self.position)],
            )
        self.area.queue_draw()

    def set_peaks(self, peaks):
        self.peaks = peaks
        self._project()
        self.area.queue_draw()

    def _project(self):
        self._columns = tuple(self.project_peaks(self.peaks, max(1, round(self._length / self.column_step))))

    def _edge_at(self, x, y):
        for edge, seconds in zip(EDGES, self.interval, strict=True):
            if edge not in self.handles or abs(x - self._x(seconds)) > self.pad:
                continue
            if (edge == "start" and y <= self.handle_size
                    or edge == "end" and y >= self._height - self.handle_size):
                return edge
        return None

    def _begin(self, gesture, x, y):
        self._drag_edge = self._edge_at(x, y)
        if self._drag_edge is None:
            gesture.set_state(Gtk.EventSequenceState.DENIED)
            return
        gesture.set_state(Gtk.EventSequenceState.CLAIMED)
        self._drag_origin = self._x(self.interval[EDGES.index(self._drag_edge)])
        self.handles[self._drag_edge].grab_focus()

    def _drag(self, _gesture, dx, _dy):
        if self._drag_edge is not None:
            self.move(self._drag_edge, self._time(self._drag_origin + dx))

    def _click(self, _gesture, _count, x, y):
        if self._edge_at(x, y) is None:
            self.area.grab_focus()
            self.seek(self._time(x))

    def _keys(self, widget, target):
        key = Gtk.EventControllerKey()
        key.connect("key-pressed", lambda _c, value, _code, state: self.key(target, value, state))
        widget.add_controller(key)

    def key(self, target, key, state):
        if key not in (Gdk.KEY_Left, Gdk.KEY_Right, Gdk.KEY_Up, Gdk.KEY_Down, Gdk.KEY_Home, Gdk.KEY_End):
            return False
        current = self.position if target == "cursor" else self.interval[EDGES.index(target)]
        if key == Gdk.KEY_Home:
            seconds = 0.0
        elif key == Gdk.KEY_End:
            seconds = self.duration
        else:
            step = 10 if state & Gdk.ModifierType.SHIFT_MASK else 1
            seconds = current + (-step if key in (Gdk.KEY_Left, Gdk.KEY_Down) else step)
        if target == "cursor":
            self.seek(seconds)
        else:
            self.move(target, seconds)
        return True

    def _draw(self, _area, cr, _width, height):
        def ink(widget):
            colour = widget.get_color()
            cr.set_source_rgba(colour.red, colour.green, colour.blue, colour.alpha)

        top, bottom = self.handle_size, height - self.handle_size
        middle = height / 2
        span = max(self.stroke, (bottom - top) / 2)
        first, last = map(self._x, self.interval)
        cr.set_line_width(self.stroke)
        columns = self._columns or ((0.0, 0.0),) * max(1, round(self._length / self.column_step))
        for role, left, right in (("excluded", self.pad, first), ("included", first, last),
                                  ("excluded", last, self.pad + self._length)):
            cr.save()
            cr.rectangle(left, top, max(0.0, right - left), max(0.0, bottom - top))
            cr.clip()
            ink(self.palette[role])
            for index, (low, high) in enumerate(columns):
                x = self.pad + (index + .5) * self._length / len(columns)
                cr.move_to(x, middle - high * span)
                cr.line_to(x, max(middle - low * span, middle - high * span + self.stroke))
            cr.stroke()
            cr.restore()

        ink(self.palette["excluded"])
        cr.set_dash([self.stroke, self.stroke])
        for mark in self.markers:
            x = self._x(mark)
            cr.move_to(x, top)
            cr.line_to(x, bottom)
        cr.stroke()
        cr.set_dash([])

        ink(self.palette["included"])
        for x, y1, y2 in ((first, self.pad, bottom), (last, top, height - self.pad)):
            cr.move_to(x, y1)
            cr.line_to(x, y2)
        cr.stroke()

        if self.seek is not None:
            ink(self.area)
            cr.set_line_width(self.stroke * 2)
            x = self._x(self.position)
            cr.move_to(x, top)
            cr.line_to(x, bottom)
            cr.stroke()
