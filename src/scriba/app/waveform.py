"""Decode the trim envelope and stream the same mix from an exact seek point."""

from __future__ import annotations

import subprocess
import tempfile
import wave
from pathlib import Path

from scriba.app.engines import ffmpeg
from scriba.app.log import complain
from scriba.app.task import Failure, check
from scriba.core import waveform
from scriba.data import waveform_cache
from scriba.i18n import _

COLUMNS = 1600
PEAK_RATE = 2400
LISTEN_RATE = 16000
# Bump when changing the decoded signal, even if the PCM rate stays the same.
SIGNAL_VERSION = 1


def source_info(source, cancelled=None) -> tuple[Path, ffmpeg.Media]:
    """Resolve the original and its tracks before either consumer needs PCM."""
    check(cancelled)
    source = source() if callable(source) else source
    if source is None:
        raise Failure(_("The complete recording is missing."), "no trim source")
    if isinstance(source, tuple):
        return source
    path = Path(source)
    return path, ffmpeg.probe(path, cancelled)


def _arguments(source, output, rate, start, duration, media):
    if not media.sound_tracks:
        raise Failure(_("This file has no audio track."), str(source))
    # Any track of a Scriba recording can contain the conversation.
    # Untagged tracks can be alternate languages, so use the first as in transcription.
    resample = f"aresample={rate}:async=1:first_pts=0,aformat=channel_layouts=mono"
    if len(media.roles) > 1:
        streams = [f"[0:a:{track.index}]{resample}[s{track.index}]" for track in media.roles]
        inputs = "".join(f"[s{track.index}]" for track in media.roles)
        graph = ";".join([*streams, f"{inputs}amix=inputs={len(streams)}:duration=longest[audio]"])
        mapping = ["-filter_complex", graph, "-map", "[audio]"]
    else:
        mapping = ["-map", "0:a:0", "-af", resample]
    seek = ["-ss", str(start)] if start else []
    return [str(ffmpeg.need("ffmpeg")), "-nostdin", "-v", "error", "-y", *seek,
            "-i", str(source), *mapping, "-vn", "-c:a", "pcm_s16le", "-f", "wav",
            "-t", str(duration - start), str(output)]


def _decode(source, output, rate, duration, cancelled, media):
    command = _arguments(source, output, rate, 0, duration, media)
    with ffmpeg.background_recording_threads():
        result = ffmpeg.run(command, cancelled=cancelled)
    if result.returncode:
        raise Failure(_("The audio could not be decoded."), result.detail)


def envelope(source, duration, cancelled=None):
    # A direct path with a cached envelope need not start a probe.
    if isinstance(source, (str, Path)):
        source, media = Path(source), None
    else:
        source, media = source_info(source, cancelled)
    stamp = waveform_cache.revision(source)
    settings = [SIGNAL_VERSION, PEAK_RATE, COLUMNS, duration]
    if cached := waveform_cache.read(source, stamp, settings, COLUMNS):
        return cached
    with tempfile.TemporaryDirectory(prefix="scriba-waveform-") as work:
        pcm = Path(work) / "peaks.wav"
        media = media or ffmpeg.probe(source, cancelled)
        _decode(source, pcm, PEAK_RATE, duration, cancelled, media)
        with wave.open(str(pcm), "rb") as decoded:
            peaks = waveform.peaks(decoded.readframes, round(duration * PEAK_RATE), COLUMNS)
    check(cancelled)
    try:
        waveform_cache.write(source, stamp, settings, peaks)
    except OSError as error:
        complain("saving the waveform cache", error)
    return peaks


def listening_stream(source, start, duration, cancelled=None):
    """Return as soon as the decoder has started. Its pipe sets the read-ahead limit."""
    source, media = source_info(source, cancelled)
    command = _arguments(source, "pipe:1", LISTEN_RATE, start, duration, media)
    command[1:1] = ["-threads", "1", "-filter_threads", "1", "-filter_complex_threads", "1"]
    command[-1:-1] = ["-flush_packets", "1"]
    check(cancelled)
    child = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                             stderr=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    return ListeningStream(child, start)


class ListeningStream:
    def __init__(self, process, start):
        self.process, self.start = process, start

    def read(self, size):
        """Only the player's streaming thread reads the pipe."""
        data = self.process.stdout.read(size)
        if not data and (status := self.process.wait()):
            raise Failure(_("The audio could not be decoded."), f"FFmpeg exited with {status}")
        return data

    def stop(self):
        """Unblock a reader before stopping its pipeline."""
        if self.process.poll() is None:
            try:
                self.process.kill()  # the decoder only writes to its output pipe
            except ProcessLookupError:
                return  # the process exited between poll and terminate

    def close(self):
        self.stop()
        self.process.stdout.close()
        self.process.wait()
