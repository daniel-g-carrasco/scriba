"""Own a GStreamer audio pipeline from the main loop."""

from __future__ import annotations

import threading

import gi

gi.require_version("Gst", "1.0")
from gi.repository import GLib, Gst  # noqa: E402

from scriba.app.task import Failure  # noqa: E402

_init_lock = threading.Lock()


def prepare_audio():
    """Plugin discovery can be slow on the first GStreamer call in a process."""
    with _init_lock:
        if not Gst.is_initialized():
            Gst.init(None)


class Playback:
    def __init__(self, chain: str, muted: bool, finished, *, low_latency=False):
        prepare_audio()
        self._finished = finished
        output = "fakesink sync=true" if muted else "autoaudiosink"
        if not muted and low_latency and Gst.ElementFactory.find("wasapi2sink") is not None:
            output = "wasapi2sink low-latency=true"
        self._pipeline = Gst.parse_launch(f"{chain} ! audioconvert ! audioresample ! {output} name=output")
        self._bus = self._pipeline.get_bus()
        self._bus.add_signal_watch()
        self._error_id = self._bus.connect("message::error", self._error)
        self._end_id = self._bus.connect("message::eos", self._end)

    def play(self) -> None:
        if self._pipeline.set_state(Gst.State.PLAYING) == Gst.StateChangeReturn.FAILURE:
            message = self._bus.pop_filtered(Gst.MessageType.ERROR)
            if message is not None:
                raise RuntimeError(message.parse_error()[0].message)
            raise RuntimeError("GStreamer could not start")

    def close(self) -> None:
        self._bus.disconnect(self._error_id)
        self._bus.disconnect(self._end_id)
        self._bus.remove_signal_watch()
        # Transitioning to NULL closes the source even during preroll.
        self._pipeline.set_state(Gst.State.NULL)

    def _error(self, _bus, message) -> None:
        self._finished(message.parse_error()[0].message)

    def _end(self, _bus, _message) -> None:
        self._finished(None)


class VoicePlayback(Playback):
    def __init__(self, clip, muted: bool, finished):
        super().__init__("filesrc name=voice ! wavparse", muted, finished)
        self._pipeline.get_by_name("voice").set_property("location", str(clip.path))


class StreamPlayback(Playback):
    """Keep reading only while the audio pipeline needs another small buffer."""

    PIPE_CHUNK = 4096

    def __init__(self, stream, muted, finished):
        super().__init__(f"appsrc name=wav max-bytes={self.PIPE_CHUNK} ! wavparse",
                         muted, finished, low_latency=True)
        self.stream = stream
        self._closed = False
        self._source = self._pipeline.get_by_name("wav")
        self._need_data = self._source.connect("need-data", self._supply_audio)

    def pause(self):
        self._pipeline.set_state(Gst.State.PAUSED)

    def started(self):
        return self._pipeline.get_state(0).state == Gst.State.PLAYING

    def position(self):
        known, timestamp = self._pipeline.query_position(Gst.Format.TIME)
        return self.stream.start + (timestamp / Gst.SECOND if known else 0)

    def close(self):
        self._closed = True
        self.stream.stop()
        super().close()
        self._source.disconnect(self._need_data)

    def _supply_audio(self, source, _requested):
        try:
            data = self.stream.read(self.PIPE_CHUNK)
        except (OSError, Failure) as error:
            GLib.idle_add(self._decode_error, error)
            return
        if not data:
            source.emit("end-of-stream")
            return
        source.emit("push-buffer", Gst.Buffer.new_wrapped(data))

    def _decode_error(self, error):
        if not self._closed:
            self._finished(error)
