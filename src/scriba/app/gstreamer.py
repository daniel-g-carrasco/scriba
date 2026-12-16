"""Serialize plugin discovery across recording, playback and echo removal."""

import threading

import gi

gi.require_version("Gst", "1.0")
from gi.repository import Gst  # noqa: E402

# is_initialized() is already true while Gst.init() is still scanning.
# Every caller must enter the lock, even on a warm registry.
_init_lock = threading.Lock()


def init() -> None:
    with _init_lock:
        if not Gst.is_initialized():
            Gst.init(None)
