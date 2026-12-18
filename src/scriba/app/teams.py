"""Read-only observations of the call program's window: Teams, or Google
Meet in a browser (core/meet.py). Pixels stay in memory, never on disk.
Teams' call, its mute and its people come from the window's elements as
core/teams.py reads them (AutomationIds first, words in reserve).

UIA and GDI live on one worker with physical coordinates. PrintWindow(2)
is tried first; a covered, unchanged frame cannot prove freshness and is
unavailable. Screen fallback is allowed only when no higher window overlaps.
A browser window is looked at only when its title is a Meet page's, and is
in a call only with Meet's leave button, by its words or by the look of the
call bar (core/meet.py, bar): a video is never a call. The window is
captured once a reading, for the bar and for who speaks.
"""
from __future__ import annotations

import ctypes
import hashlib
import math
import threading
from ctypes import wintypes as w
from dataclasses import dataclass
from pathlib import PureWindowsPath

from scriba.app import callmute as com
from scriba.app.log import complain
from scriba.core import callmute, devices, meet, teams

EVERY_S = 0.5
END_OBSERVATIONS = 6
PW_RENDERFULLCONTENT = 2
UIA_CONTROL_TYPE = 30003        # UIA_ControlTypePropertyId
BUTTON, TEXT = 50000, 50020     # UIA_ButtonControlTypeId, UIA_TextControlTypeId
VT_I4 = 3
IUIA_CREATE_OR_CONDITION = 28


@dataclass(frozen=True)
class Reading:
    state: str  # ready, minimized, no-meeting, unavailable, ended
    active: tuple[str, ...] = ()
    people: int = 0
    title: str = ""
    meeting: bool = False
    tiles: int | None = None
    capture_source: str = ""
    covered: bool | None = None
    error: bool = False
    border_sides: tuple[float, float, float, float] | None = None
    border_bands: teams.Bands | None = None
    remote_names: tuple[str, ...] = ()
    browser: str = ""               # the browser's executable ("chrome") of a Meet call; "" for Teams
    mute: str = callmute.UNKNOWN    # the user's microphone in the call, where the window says it
    names: tuple[str, ...] = ()     # every person read, the user too where known: for the default title

    @property
    def in_call(self) -> bool:
        """Whether the window showed a call, also one whose picture was not read."""
        return self.meeting or self.state in ("ready", "minimized", "present")


class CapturePolicy:
    """Conservative freshness gate; a static covered frame is not evidence."""
    def __init__(self):
        self.previous = None

    def choose(self, printed: bytes | None, screen: bytes | None) -> bytes | None:
        digest = hashlib.blake2b(printed, digest_size=16).digest() if printed else None
        # GDI often leaves alpha zero, so alpha is deliberately ignored.
        nonblack = printed is not None and any(printed[i] > 16 for i in range(len(printed)) if i % 4 != 3)
        fresh = nonblack and self.previous is not None and digest != self.previous
        self.previous = digest
        if screen is not None:
            return printed if nonblack and printed == screen else screen
        return printed if fresh else None


@dataclass(frozen=True)
class _Frame:
    """A window's picture in memory: top-down BGRA, its size and dpi."""
    pixels: bytes
    width: int
    height: int
    dpi: int


class _BitmapInfo(ctypes.Structure):
    _fields_ = [("size", w.DWORD), ("width", w.LONG), ("height", w.LONG),
                ("planes", w.WORD), ("bits", w.WORD), ("compression", w.DWORD),
                ("image_size", w.DWORD), ("xppm", w.LONG), ("yppm", w.LONG),
                ("used", w.DWORD), ("important", w.DWORD), ("colors", w.DWORD * 3)]


class Reader(com.Indicator):
    """COM ownership follows Indicator; no control is ever invoked or clicked."""
    names = True

    def __init__(self, *, names=True):
        self.names = names
        super().__init__()
        self._true = ctypes.c_void_p()
        self._meet_condition = ctypes.c_void_p()
        self._dpi = None
        self._policy, self._window = CapturePolicy(), None
        self._looked = None
        self.capture_source = "unavailable"
        self.covered = None
        try:
            self._gdi = ctypes.WinDLL("gdi32", use_last_error=True)
            self._kernel = ctypes.WinDLL("kernel32", use_last_error=True)
            self._signatures()
            self._dpi = self._user32.SetThreadDpiAwarenessContext(ctypes.c_void_p(-4))
            if not self._dpi:
                raise ctypes.WinError(ctypes.get_last_error())
            com._checked(com._method(self._uia, 21, ctypes.POINTER(ctypes.c_void_p))(
                self._uia, ctypes.byref(self._true)), "CreateTrueCondition")
            self._meet_condition = self._buttons_or_texts()
        except BaseException:
            self.close()
            raise

    def _buttons_or_texts(self):
        """A Meet page has hundreds of elements: only buttons and texts are read."""
        made = []
        try:
            for kind in (BUTTON, TEXT):
                made.append(self._property_condition(UIA_CONTROL_TYPE, com._VARIANT(vt=VT_I4, value=kind)))
            either = ctypes.c_void_p()
            com._checked(com._method(self._uia, IUIA_CREATE_OR_CONDITION, ctypes.c_void_p, ctypes.c_void_p,
                                     ctypes.POINTER(ctypes.c_void_p))(self._uia, made[0], made[1], ctypes.byref(either)),
                         "CreateOrCondition")
            return either
        finally:
            for condition in made:
                com._release(condition)

    def _signatures(self):
        self._enum_proc = ctypes.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)
        entries = [
            (self._user32, "EnumWindows", [self._enum_proc, w.LPARAM], w.BOOL),
            (self._user32, "GetWindowThreadProcessId", [w.HWND, ctypes.POINTER(w.DWORD)], w.DWORD),
            (self._user32, "IsWindowVisible", [w.HWND], w.BOOL),
            (self._user32, "IsIconic", [w.HWND], w.BOOL),
            (self._user32, "GetWindowRect", [w.HWND, ctypes.POINTER(w.RECT)], w.BOOL),
            (self._user32, "GetDpiForWindow", [w.HWND], w.UINT),
            (self._user32, "GetWindow", [w.HWND, w.UINT], w.HWND),
            (self._user32, "GetDC", [w.HWND], w.HDC),
            (self._user32, "ReleaseDC", [w.HWND, w.HDC], ctypes.c_int),
            (self._user32, "PrintWindow", [w.HWND, w.HDC, w.UINT], w.BOOL),
            (self._user32, "SetThreadDpiAwarenessContext", [ctypes.c_void_p], ctypes.c_void_p),
            (self._user32, "GetWindowTextW", [w.HWND, w.LPWSTR, ctypes.c_int], ctypes.c_int),
            (self._gdi, "CreateCompatibleDC", [w.HDC], w.HDC),
            (self._gdi, "DeleteDC", [w.HDC], w.BOOL),
            (self._gdi, "CreateDIBSection", [w.HDC, ctypes.POINTER(_BitmapInfo), w.UINT,
                                            ctypes.POINTER(ctypes.c_void_p), w.HANDLE, w.DWORD], w.HBITMAP),
            (self._gdi, "SelectObject", [w.HDC, w.HANDLE], w.HANDLE),
            (self._gdi, "DeleteObject", [w.HANDLE], w.BOOL),
            (self._gdi, "BitBlt", [w.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                   w.HDC, ctypes.c_int, ctypes.c_int, w.DWORD], w.BOOL),
            (self._kernel, "OpenProcess", [w.DWORD, w.BOOL, w.DWORD], w.HANDLE),
            (self._kernel, "QueryFullProcessImageNameW", [w.HANDLE, w.DWORD, w.LPWSTR,
                                                          ctypes.POINTER(w.DWORD)], w.BOOL),
            (self._kernel, "CloseHandle", [w.HANDLE], w.BOOL),
        ]
        for library, name, args, result in entries:
            function = getattr(library, name)
            function.argtypes, function.restype = args, result

    def _call_windows(self):
        """(window, browser) of every Teams window ("" as browser) and of
        every visible browser window whose title is a Meet page."""
        windows = []
        def visit(hwnd, _):
            pid = w.DWORD()
            self._user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            process = self._kernel.OpenProcess(0x1000, False, pid.value)
            if process:
                try:
                    text, length = ctypes.create_unicode_buffer(32768), w.DWORD(32768)
                    if self._kernel.QueryFullProcessImageNameW(process, 0, text, ctypes.byref(length)):
                        name = devices.program_name(PureWindowsPath(text.value).name)
                        if name == teams.EXECUTABLE:
                            windows.append((hwnd, ""))
                        elif (name in devices.BROWSERS and self._user32.IsWindowVisible(hwnd)
                              and meet.call_title(self._window_text(hwnd)) is not None):
                            windows.append((hwnd, name))
                finally:
                    self._kernel.CloseHandle(process)
            return True
        callback = self._enum_proc(visit)
        if not self._user32.EnumWindows(callback, 0):
            raise ctypes.WinError(ctypes.get_last_error())
        return windows

    def _window_text(self, hwnd) -> str:
        text = ctypes.create_unicode_buffer(512)
        return text.value if self._user32.GetWindowTextW(hwnd, text, len(text)) else ""

    def _meet_elements(self, hwnd):
        """(elements, window's rectangle, dpi) of a Meet window: its buttons
        and texts, as core/meet.py reads them."""
        root, found = ctypes.c_void_p(), ctypes.c_void_p()
        try:
            com._checked(com._method(self._uia, 6, w.HWND, ctypes.POINTER(ctypes.c_void_p))(
                self._uia, hwnd, ctypes.byref(root)), "ElementFromHandle")
            com._checked(com._method(root, 6, ctypes.c_int, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p))(
                root, 4, self._meet_condition, ctypes.byref(found)), "FindAll")
            count = ctypes.c_int()
            com._checked(com._method(found, 3, ctypes.POINTER(ctypes.c_int))(found, ctypes.byref(count)), "Length")
            elements = []
            for index in range(count.value):
                element = ctypes.c_void_p()
                try:
                    com._checked(com._method(found, 4, ctypes.c_int, ctypes.POINTER(ctypes.c_void_p))(
                        found, index, ctypes.byref(element)), "GetElement")
                    name = self._text(element, 23)
                    if not name:
                        continue
                    kind = ctypes.c_int()
                    com._checked(com._method(element, 21, ctypes.POINTER(ctypes.c_int))(
                        element, ctypes.byref(kind)), "ControlType")
                    if kind.value == BUTTON:
                        elements.append(meet.Element(meet.BUTTON, name))
                        continue
                    if not self.names:
                        continue
                    rect = w.RECT()
                    com._checked(com._method(element, 43, ctypes.POINTER(w.RECT))(
                        element, ctypes.byref(rect)), "BoundingRectangle")
                    elements.append(meet.Element(meet.TEXT, name, self._text(element, 30),
                                                 (rect.left, rect.top, rect.right, rect.bottom)))
                finally:
                    com._release(element)
            return elements, self._rect(hwnd), self._user32.GetDpiForWindow(hwnd) or 96
        finally:
            com._release(found)
            com._release(root)

    def _meet_look(self, hwnd):
        """(meet.Page, the frame or None) of a Meet window: its words, and
        the call bar's look where the words do not tell the call and the
        mute (another language); the frame is kept for who speaks."""
        elements, window, dpi = self._meet_elements(hwnd)
        page = meet.page(elements, window, dpi=dpi)
        if page.in_call and page.mute != callmute.UNKNOWN:
            return page, None
        if self._user32.IsIconic(hwnd) or not self._user32.IsWindowVisible(hwnd):
            return page, None
        frame = self._frame(hwnd)
        if frame is None:
            return page, None
        look = meet.bar(frame.pixels, frame.width, frame.height, frame.width * 4, dpi=frame.dpi)
        return meet.page(elements, window, dpi=dpi, look=look), frame

    def _elements(self, hwnd) -> teams.Window:
        """The Teams window as core/teams.py reads it: every element's
        AutomationId and control type, the name and rectangle of those it
        wants. Without names only the call and the microphone are read."""
        root, found = ctypes.c_void_p(), ctypes.c_void_p()
        try:
            com._checked(com._method(self._uia, 6, w.HWND, ctypes.POINTER(ctypes.c_void_p))(
                self._uia, hwnd, ctypes.byref(root)), "ElementFromHandle")
            com._checked(com._method(root, 6, ctypes.c_int, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p))(
                root, 4, self._true, ctypes.byref(found)), "FindAll")
            count = ctypes.c_int()
            com._checked(com._method(found, 3, ctypes.POINTER(ctypes.c_int))(found, ctypes.byref(count)), "Length")
            elements = []
            for index in range(count.value):
                element = ctypes.c_void_p()
                try:
                    com._checked(com._method(found, 4, ctypes.c_int, ctypes.POINTER(ctypes.c_void_p))(
                        found, index, ctypes.byref(element)), "GetElement")
                    automation_id = self._text(element, 29)
                    if not self.names:
                        if automation_id in teams.IDS.values():
                            name = self._text(element, 23) if automation_id == teams.IDS["microphone"] else ""
                            elements.append(teams.Element(automation_id, 0, name))
                        continue
                    kind = ctypes.c_int()
                    com._checked(com._method(element, 21, ctypes.POINTER(ctypes.c_int))(
                        element, ctypes.byref(kind)), "ControlType")
                    if not teams.wanted(automation_id, kind.value):
                        elements.append(teams.Element(automation_id, kind.value))
                        continue
                    rect = w.RECT()
                    com._checked(com._method(element, 43, ctypes.POINTER(w.RECT))(
                        element, ctypes.byref(rect)), "BoundingRectangle")
                    elements.append(teams.Element(automation_id, kind.value, self._text(element, 23),
                                                  (rect.left, rect.top, rect.right, rect.bottom)))
                except com.ElementGone:
                    continue        # gone since FindAll: the others are still read
                finally:
                    com._release(element)
            return teams.window(elements)
        finally:
            com._release(found)
            com._release(root)

    def _capture(self, hwnd, rect, screen=False):
        left, top, right, bottom = rect
        width, height = right - left, bottom - top
        if width <= 0 or height <= 0 or width * height > 32_000_000:
            return None
        source = self._user32.GetDC(None)
        dc, bitmap, old = None, None, None
        try:
            if not source:
                raise ctypes.WinError(ctypes.get_last_error())
            dc = self._gdi.CreateCompatibleDC(source)
            info = _BitmapInfo(size=40, width=width, height=-height, planes=1, bits=32)
            bits = ctypes.c_void_p()
            bitmap = self._gdi.CreateDIBSection(source, ctypes.byref(info), 0, ctypes.byref(bits), None, 0)
            if not dc or not bitmap or not bits:
                raise ctypes.WinError(ctypes.get_last_error())
            old = self._gdi.SelectObject(dc, bitmap)
            ctypes.memset(bits, 0, width * height * 4)
            ok = (self._gdi.BitBlt(dc, 0, 0, width, height, source, left, top, 0x00CC0020) if screen else
                  self._user32.PrintWindow(hwnd, dc, PW_RENDERFULLCONTENT))
            return ctypes.string_at(bits, width * height * 4) if ok else None
        finally:
            if old:
                self._gdi.SelectObject(dc, old)
            if bitmap:
                self._gdi.DeleteObject(bitmap)
            if dc:
                self._gdi.DeleteDC(dc)
            if source:
                self._user32.ReleaseDC(None, source)

    def _frame(self, hwnd) -> _Frame | None:
        """The window's picture, through the freshness gate (CapturePolicy);
        None when it cannot be trusted. Once a reading at most: the gate
        compares each picture with the one before."""
        if self._window != hwnd:
            self._policy, self._window = CapturePolicy(), hwnd
        self._looked = hwnd
        rect = self._rect(hwnd)
        printed = self._capture(hwnd, rect)
        self.covered = not self._uncovered(hwnd, rect)
        screen = self._capture(hwnd, rect, screen=True) if not self.covered else None
        pixels = self._policy.choose(printed, screen)
        if pixels is None:
            return None
        self.capture_source = "print-window" if pixels is printed else "screen"
        left, top, right, bottom = rect
        return _Frame(pixels, right - left, bottom - top, self._user32.GetDpiForWindow(hwnd) or 96)

    def read(self):
        self.capture_source = "unavailable"
        self.covered = None
        self._looked = None
        for hwnd, browser in self._call_windows():
            frame = None
            if browser:
                page, frame = self._meet_look(hwnd)
                meeting, mute = page.in_call, page.mute
                if not self.names:
                    if meeting:
                        return Reading("present", meeting=True, browser=browser, mute=mute)
                    continue
                tiles = [(teams.Person(name), rect) for name, rect in page.labels]
                title = (meet.call_title(self._window_text(hwnd)) or "") if meeting else ""
                # Meet does not mark the user's own tile: every label counts, once
                remote_names = names = tuple(dict.fromkeys(person.name for person, _rect in tiles))
                people = len(remote_names)
            else:
                window = self._elements(hwnd)
                meeting, mute, tiles = window.in_call, window.mute, list(window.tiles)
                title = teams.window_title(self._window_text(hwnd)) if meeting and self.names else ""
                remote_names, names, people = window.remote_names, window.names, window.people
            if not meeting:
                continue
            call = {"browser": browser, "mute": mute}
            if not self.names:
                return Reading("present", meeting=True, **call)
            known = {"people": people, "title": title, "remote_names": remote_names, "names": names}
            if self._window != hwnd:
                self._policy, self._window = CapturePolicy(), hwnd
            if self._user32.IsIconic(hwnd):
                self._policy = CapturePolicy()
                return Reading("minimized", **known, **call)
            if not self._user32.IsWindowVisible(hwnd) or not tiles:
                return Reading("unavailable", meeting=True, **known, **call)
            rect = self._rect(hwnd)
            if frame is None:
                frame = self._frame(hwnd)
            if frame is None:
                return Reading("unavailable", meeting=True, tiles=len(tiles), covered=self.covered, **known, **call)
            left, top = rect[0], rect[1]
            pixels, width, height, dpi = frame.pixels, frame.width, frame.height, frame.dpi
            active = []
            best_sides = None
            best_bands = teams.NO_BANDS
            for person, (a, b, c, d) in tiles:
                if person.own:
                    continue
                tile = (math.floor(a - left), math.floor(b - top), math.ceil(c - left), math.ceil(d - top))
                if browser:
                    # the label's rectangle: Meet's border closes around it
                    if meet.speaking(pixels, width, height, width * 4, tile, dpi=dpi):
                        active.append(person.name)
                    continue
                border = teams.border(pixels, width, height, width * 4, tile, dpi=dpi)
                best_sides = (border.sides if best_sides is None else
                              tuple(map(max, best_sides, border.sides)))
                best_bands = teams.strongest_bands(best_bands, border.bands)
                if border.active:
                    active.append(person.name)
            return Reading("ready", tuple(dict.fromkeys(active)), tiles=len(tiles),
                           capture_source=self.capture_source, covered=self.covered, border_sides=best_sides,
                           border_bands=best_bands if best_sides is not None else None, **known, **call)
        if self._looked is None:
            # a Meet page looked at out of a call keeps its gate: the next
            # picture is compared with this one (a covered window's call is
            # then seen by its look)
            self._policy, self._window = CapturePolicy(), None
        return Reading("no-meeting")

    def _uncovered(self, hwnd, rect):
        """Conservative z-order check: even a partial overlap disables screen fallback."""
        left, top, right, bottom = rect
        above = self._user32.GetWindow(hwnd, 3)  # GW_HWNDPREV
        while above:
            if self._user32.IsWindowVisible(above) and not self._user32.IsIconic(above):
                other = self._rect(above)
                if max(left, other[0]) < min(right, other[2]) and max(top, other[1]) < min(bottom, other[3]):
                    return False
            above = self._user32.GetWindow(above, 3)
        return True

    def _rect(self, hwnd):
        rect = w.RECT()
        if not self._user32.GetWindowRect(hwnd, ctypes.byref(rect)):
            raise ctypes.WinError(ctypes.get_last_error())
        return rect.left, rect.top, rect.right, rect.bottom

    def close(self):
        com._release(getattr(self, "_true", None))
        com._release(getattr(self, "_meet_condition", None))
        self._true, self._meet_condition = ctypes.c_void_p(), ctypes.c_void_p()
        if getattr(self, "_dpi", None):
            self._user32.SetThreadDpiAwarenessContext(self._dpi)
            self._dpi = None
        super().close()


def follow(told, stop: threading.Event, every=EVERY_S, opener=Reader, *, identity=None) -> bool:
    """Until `stop` is set: the call's window read every `every` seconds
    and given to `told`. A window that cannot be opened at all gives one
    reading with its error and False (said in the log): the caller says
    that the call's window is not read."""
    reader = com.opened(opener, "opening Teams observations")
    if reader is None:
        told(Reading("unavailable", error=True))
        return False
    saw_meeting = False
    absent = 0
    try:
        while not stop.is_set():
            try:
                if identity is not None:
                    epoch = identity()
                    reader.names = epoch is not None
                reading = reader.read()
            except com.ElementGone:
                # the window changed while it was read: a missed reading, the next one is right
                reading = Reading("unavailable", covered=getattr(reader, "covered", None))
            except OSError as error:
                complain("reading Teams observations", error)
                reading = Reading("unavailable", error=True, covered=getattr(reader, "covered", None))
            saw_meeting = saw_meeting or reading.in_call
            absent = absent + 1 if saw_meeting and reading.state == "no-meeting" else 0
            if absent == END_OBSERVATIONS:
                reading = Reading("ended")
                saw_meeting = False
            if identity is None:
                told(reading)
            else:
                told(reading, epoch=epoch if epoch is not None else -1)
            if stop.wait(every):
                break
    finally:
        reader.close()
    return True
