"""Windows 11's microphone indicator in the notification area, read with UI
Automation through COM and ctypes, and followed once a second while a
recording asks for it (core/callmute.py says what the words mean).

The indicator is a descendant of the taskbar's window (class Shell_TrayWnd)
with the AutomationId "SystemTrayIcon" and one of INDICATOR_CLASSES, whose
name speaks of the microphone (core/callmute.py, microphone_line); found
the same way PowerShell's System.Windows.Automation found it on 2026-11-13
("SystemTray.AccentButton", "Microfono ...") and on 2026-12-04, Windows 11
build 26100 ("SystemTray.AccentText", "Privacy" then "Microfono in uso
da:"). Windows only; one IUIAutomation per thread (COM's apartment).

Every COM method is called through its slot in the interface's table, with
the argument and result types set (UIAutomationClient.h's order).

UI Automation starts itself at the first condition a process asks for, and
starts again once every IUIAutomation of the process is released. A second
thread that asks for a condition while the first one's is still starting
it gets E_FAIL (measured on 18/12/2026, Windows 11 26100: two threads
together, 175 openings failed out of 400; none with the conditions asked
one at a time, none while a third thread kept its own open). A recording
starts two such threads at once, the mute's and the call window's, so the
conditions are made in one place, one thread at a time, and an E_FAIL is
asked again (Indicator._property_condition).

The indicator's own phrases are read once from the package that draws it
(system_phrases): the state is then told in whatever language Windows
shows, and the word tables of core/callmute.py are the reserve.
"""

from __future__ import annotations

import ctypes
import functools
import threading
import time
import uuid
from collections.abc import Callable
from ctypes import wintypes

from scriba.app.log import complain, note
from scriba.core import callmute

EVERY_S = 1.0
TRAY_CLASS = "Shell_TrayWnd"
INDICATOR_ID = "SystemTrayIcon"
INDICATOR_CLASSES = ("SystemTray.AccentButton", "SystemTray.AccentText")

UIA_AUTOMATION_ID = 30011       # UIA_AutomationIdPropertyId
TREE_SCOPE_DESCENDANTS = 4
VT_BSTR = 8
CLSCTX_INPROC_SERVER = 1
RPC_E_CHANGED_MODE = 0x80010106
E_FAIL = 0x80004005
UIA_E_ELEMENTNOTAVAILABLE = 0x80040201

# a condition refused with E_FAIL is asked again: at once it was given by the
# eighth try at the latest (18/12/2026), here with a pause between two
CONDITION_TRIES = 5
CONDITION_WAIT_S = 0.05
_CONDITIONS = threading.Lock()      # one thread at a time asks UI Automation for a condition

# slots in the interfaces' tables (IUnknown takes 0-2)
IUIA_ELEMENT_FROM_HANDLE, IUIA_CREATE_PROPERTY_CONDITION = 6, 23
ELEMENT_FIND_ALL, ELEMENT_NAME, ELEMENT_CLASS_NAME = 6, 23, 30
ARRAY_LENGTH, ARRAY_ELEMENT = 3, 4


# the package that draws the notification area, and its phrases for the
# microphone (read on 06/12/2026, Windows 11 26100: core/callmute.py)
SHELL_FAMILY = "MicrosoftWindows.Client.Core_cw5n1h2txyewy"
SHELL_RESOURCES = "ms-resource://MicrosoftWindows.Client.Core/SystemTray/Resources/"
PHRASE_KEYS = {
    "muted": ("MicrophoneMutedPrefix",),
    "unmuted": ("MicrophoneUnmutedPrefix",),
    "microphone": ("PrivacyTooltipMicInUseBy", "PrivacyTooltipAppsUsingMic"),
}
ERROR_INSUFFICIENT_BUFFER = 122


def _shell_package() -> str:
    """The full name of the package that draws the notification area;
    OSError when Windows has none of that family (Windows 10, an older 11)."""
    kernel = ctypes.WinDLL("kernel32")
    lookup = kernel.GetPackagesByPackageFamily
    lookup.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(wintypes.UINT), ctypes.POINTER(wintypes.LPWSTR),
                       ctypes.POINTER(wintypes.UINT), wintypes.LPWSTR]
    lookup.restype = ctypes.c_long
    count, length = wintypes.UINT(0), wintypes.UINT(0)
    result = lookup(SHELL_FAMILY, ctypes.byref(count), None, ctypes.byref(length), None)
    if result not in (0, ERROR_INSUFFICIENT_BUFFER) or not count.value:
        raise OSError(f"GetPackagesByPackageFamily: {result}, {count.value} packages")
    names, text = (wintypes.LPWSTR * count.value)(), ctypes.create_unicode_buffer(length.value)
    result = lookup(SHELL_FAMILY, ctypes.byref(count), names, ctypes.byref(length), text)
    if result != 0 or not names[0]:
        raise OSError(f"GetPackagesByPackageFamily: {result}")
    return names[0]


def _resource(package: str, key: str) -> str:
    """A string of the package's resources in the language Windows shows;
    OSError when it has no such key."""
    load = ctypes.WinDLL("shlwapi").SHLoadIndirectString
    load.argtypes = [wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.UINT, ctypes.c_void_p]
    load.restype = ctypes.c_long
    text = ctypes.create_unicode_buffer(512)
    _checked(load(f"@{{{package}?{SHELL_RESOURCES}{key}}}", text, len(text), None), "SHLoadIndirectString")
    return text.value


@functools.cache
def system_phrases() -> callmute.Phrases:
    """The microphone indicator's phrases as this Windows words them, read
    once; no phrases (the tables then) where they cannot be read, said in
    the log once."""
    try:
        package = _shell_package()
        found = {kind: tuple(_resource(package, key) for key in keys) for kind, keys in PHRASE_KEYS.items()}
    except (OSError, AttributeError) as e:        # AttributeError: a Windows without the function
        note(f"the microphone indicator's phrases are not readable from Windows, the word tables are used: {e}")
        return callmute.NO_PHRASES
    return callmute.Phrases.of(**found)


class _GUID(ctypes.Structure):
    _fields_ = [("data1", ctypes.c_uint32), ("data2", ctypes.c_uint16), ("data3", ctypes.c_uint16),
                ("data4", ctypes.c_ubyte * 8)]

    @classmethod
    def parse(cls, text: str) -> _GUID:
        return cls.from_buffer_copy(uuid.UUID(text).bytes_le)


class _VARIANT(ctypes.Structure):
    _fields_ = [("vt", ctypes.c_ushort), ("r1", ctypes.c_ushort), ("r2", ctypes.c_ushort), ("r3", ctypes.c_ushort),
                ("value", ctypes.c_void_p), ("extra", ctypes.c_void_p)]


CLSID_CUIAUTOMATION = _GUID.parse("ff48dba4-60ef-4201-aa87-54103eef594e")
IID_IUIAUTOMATION = _GUID.parse("30cbe57d-d9d0-452a-ab13-7ac5ac4825ee")


def _method(pointer, slot: int, *types):
    table = ctypes.cast(pointer, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    return ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, *types)(table[slot])


def _release(pointer) -> None:
    if pointer:
        table = ctypes.cast(pointer, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
        ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)(table[2])(pointer)


class ComError(OSError):
    """A COM call that failed: the operation, a word of this code, and its
    HRESULT. The shared log records these without the exception text."""

    def __init__(self, operation: str, hresult: int) -> None:
        super().__init__(f"{operation}: 0x{hresult:08X}")
        self.operation, self.hresult = operation, hresult


class ElementGone(ComError):
    """UIA_E_ELEMENTNOTAVAILABLE: the element went away between finding it
    and reading it (a tray icon or a tile that changed, a window that
    closed). An expected missed reading, not a fault: the element is
    skipped, and the next reading finds the screen as it is now."""


def _checked(hr: int, what: str) -> None:
    if hr < 0:
        hr &= 0xffffffff
        raise (ElementGone if hr == UIA_E_ELEMENTNOTAVAILABLE else ComError)(what, hr)


def opened(opener: Callable[[], object], where: str):
    """What `opener` makes on this thread, or None when UI Automation does
    not open: said in the log under `where`, and the caller says what is
    not followed. The one way a watch of the recording opens it."""
    try:
        return opener()
    except OSError as e:
        complain(where, e)
        return None


class Indicator:
    """The microphone indicator, read on the thread that made this object.
    `read()`: its name, None when there is none (no app uses the microphone);
    OSError when the reading fails. close() when done."""

    def __init__(self, phrases: callmute.Phrases | None = None) -> None:
        self.phrases = system_phrases() if phrases is None else phrases
        self._ole = ctypes.WinDLL("ole32")
        self._oleaut = ctypes.WinDLL("oleaut32")
        self._user32 = ctypes.WinDLL("user32", use_last_error=True)
        self._ole.CoInitializeEx.argtypes = [ctypes.c_void_p, wintypes.DWORD]
        self._ole.CoInitializeEx.restype = ctypes.c_long
        self._ole.CoUninitialize.argtypes = []
        self._ole.CoUninitialize.restype = None
        self._ole.CoCreateInstance.argtypes = [ctypes.POINTER(_GUID), ctypes.c_void_p, wintypes.DWORD,
                                               ctypes.POINTER(_GUID), ctypes.POINTER(ctypes.c_void_p)]
        self._ole.CoCreateInstance.restype = ctypes.c_long
        self._oleaut.SysAllocString.argtypes = [wintypes.LPCWSTR]
        self._oleaut.SysAllocString.restype = ctypes.c_void_p
        self._oleaut.SysFreeString.argtypes = [ctypes.c_void_p]
        self._oleaut.SysFreeString.restype = None
        self._user32.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
        self._user32.FindWindowW.restype = wintypes.HWND
        started = self._ole.CoInitializeEx(None, 0)      # COINIT_MULTITHREADED: a worker of its own
        if started < 0 and started & 0xffffffff != RPC_E_CHANGED_MODE:
            _checked(started, "CoInitializeEx")
        self._started = started >= 0
        self._uia = ctypes.c_void_p()
        self._condition = ctypes.c_void_p()
        try:
            _checked(self._ole.CoCreateInstance(ctypes.byref(CLSID_CUIAUTOMATION), None, CLSCTX_INPROC_SERVER,
                                                ctypes.byref(IID_IUIAUTOMATION), ctypes.byref(self._uia)),
                     "CoCreateInstance(CUIAutomation)")
            text = self._oleaut.SysAllocString(INDICATOR_ID)
            try:
                self._condition = self._property_condition(UIA_AUTOMATION_ID, _VARIANT(vt=VT_BSTR, value=text))
            finally:
                self._oleaut.SysFreeString(text)
        except BaseException:
            self.close()
            raise

    def _property_condition(self, property_id: int, value: _VARIANT) -> ctypes.c_void_p:
        """The condition "this property has this value", the caller's to
        release. Made by one thread at a time, and asked again a few times
        when UI Automation, still starting, refuses it (the module's note)."""
        create = _method(self._uia, IUIA_CREATE_PROPERTY_CONDITION, ctypes.c_int, _VARIANT,
                         ctypes.POINTER(ctypes.c_void_p))
        made = ctypes.c_void_p()
        with _CONDITIONS:
            for left in range(CONDITION_TRIES - 1, -1, -1):
                hr = create(self._uia, property_id, value, ctypes.byref(made))
                if hr & 0xffffffff != E_FAIL or not left:
                    break
                time.sleep(CONDITION_WAIT_S)
        _checked(hr, "CreatePropertyCondition")
        return made

    def _text(self, element, slot: int) -> str:
        bstr = ctypes.c_void_p()
        _checked(_method(element, slot, ctypes.POINTER(ctypes.c_void_p))(element, ctypes.byref(bstr)), "property")
        try:
            return ctypes.wstring_at(bstr.value) if bstr.value else ""
        finally:
            self._oleaut.SysFreeString(bstr)

    def read(self) -> str | None:
        tray = self._user32.FindWindowW(TRAY_CLASS, None)
        if not tray:
            return None
        root, found = ctypes.c_void_p(), ctypes.c_void_p()
        try:
            _checked(_method(self._uia, IUIA_ELEMENT_FROM_HANDLE, wintypes.HWND, ctypes.POINTER(ctypes.c_void_p))(
                self._uia, tray, ctypes.byref(root)), "ElementFromHandle")
            _checked(_method(root, ELEMENT_FIND_ALL, ctypes.c_int, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p))(
                root, TREE_SCOPE_DESCENDANTS, self._condition, ctypes.byref(found)), "FindAll")
            if not found:
                return None
            count = ctypes.c_int()
            _checked(_method(found, ARRAY_LENGTH, ctypes.POINTER(ctypes.c_int))(found, ctypes.byref(count)), "Length")
            for i in range(count.value):
                element = ctypes.c_void_p()
                _checked(_method(found, ARRAY_ELEMENT, ctypes.c_int, ctypes.POINTER(ctypes.c_void_p))(
                    found, i, ctypes.byref(element)), "GetElement")
                try:
                    if self._text(element, ELEMENT_CLASS_NAME) not in INDICATOR_CLASSES:
                        continue
                    name = self._text(element, ELEMENT_NAME)
                    if callmute.microphone_line(name, self.phrases):
                        return name
                except ElementGone:
                    continue
                finally:
                    _release(element)
            return None
        finally:
            _release(found)
            _release(root)

    def close(self) -> None:
        _release(self._condition)
        _release(self._uia)
        self._condition, self._uia = ctypes.c_void_p(), ctypes.c_void_p()
        if self._started:
            self._ole.CoUninitialize()
            self._started = False


def follow(told: Callable[[str], None], stop: threading.Event, every: float = EVERY_S,
           opener: Callable[[], Indicator] = Indicator) -> bool:
    """Until `stop` is set: the indicator read every `every` seconds and its
    state (core/callmute.py) given to `told`, also when it did not change.
    A failed reading keeps the last state; the indicator that cannot be
    opened at all gives UNKNOWN once and False (said in the log): the
    caller says that the mute is not followed from here."""
    indicator = opened(opener, "opening UI Automation for the call's mute")
    if indicator is None:
        told(callmute.UNKNOWN)
        return False
    reading = callmute.Reading(getattr(indicator, "phrases", callmute.NO_PHRASES))
    try:
        while not stop.wait(every):
            try:
                state = reading.read(indicator.read())
            except OSError:
                state = reading.failed()
            told(state)
    finally:
        indicator.close()
    return True
