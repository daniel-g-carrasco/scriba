"""Exercise the shipped program without a window, devices, models or network."""

import gettext
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing

from scriba import WINDOWS, i18n


def _recording() -> None:
    from scriba.app import recorder
    from scriba.gui.playback import prepare_audio

    # Race the first lookup against playback on a fresh registry. GStreamer
    # sets its initialized flag before it finishes discovering the plugins.
    with ThreadPoolExecutor(max_workers=1) as pool:
        scan = pool.submit(prepare_audio)
        while not scan.done() and not recorder.Gst.is_initialized():
            time.sleep(0.001)
        missing = recorder.missing()
        scan.result()
    if missing:
        raise RuntimeError(f"Recorder lookup failed: {', '.join(missing)}")
    for name in recorder.NEEDED:
        recorder._make(name)
    print("Recorder OK:", ", ".join(recorder.NEEDED), flush=True)


def _preview() -> None:
    from scriba.app import jobs, preview, waveform
    from scriba.gui.playback import GLib, StreamPlayback, VoicePlayback

    # Decode the shipped speech sample with the actual reduced FFmpeg build.
    # The envelope sidecar belongs next to the temporary WAV, never in the app.
    with closing(preview.prepare(jobs.SAMPLE, 0, 2)) as clip:
        if not any(low != high for low, high in waveform.envelope(clip.path, clip.duration)):
            raise RuntimeError("Empty waveform")
        # Construct the normal output without opening the audio device.
        VoicePlayback(clip, muted=False, finished=None).close()
    results = []
    with closing(waveform.listening_stream(jobs.SAMPLE, 0, 1)) as stream:
        with closing(StreamPlayback(stream, muted=True, finished=results.append)) as player:
            player.play()
            context = GLib.MainContext.default()
            deadline = time.monotonic() + 10
            while not results and time.monotonic() < deadline:
                if not context.iteration(False):
                    time.sleep(0.01)
            if not results or results[0]:
                raise RuntimeError(results[0] if results else "Preview timed out")
    print("FFprobe, FFmpeg, waveform and preview OK", flush=True)


def _echo() -> None:
    from scriba.app.engines import echo
    from scriba.app.gstreamer import Gst

    missing = [name for name in echo.ELEMENTS if Gst.ElementFactory.make(name, None) is None]
    if missing and WINDOWS:
        raise RuntimeError(f"Echo elements missing: {', '.join(missing)}")
    # Flatpak uses the platform's optional WebRTC plugin and can keep raw audio.
    print("Echo OK" if not missing else f"Optional echo unavailable: {missing}", flush=True)


def _engines() -> None:
    from scriba.app.engines import clustering, vbx  # noqa: F401 - load the numerical extensions
    from scriba.app.engines import onnx, whisper

    print("Numerical libraries OK, ONNX Runtime", onnx.api().version, flush=True)
    cli = whisper.need()
    bench = whisper.benchmark_program(cli)
    if bench is None or not bench.is_file():
        raise RuntimeError("Missing whisper-bench")
    for program in (cli, bench):
        result, text = whisper.read_help(program)
        if result.returncode:
            raise RuntimeError(f"{program.name} exited with {result.returncode}: {result.detail}")
        if program == cli:
            whisper.require_flags(whisper.parse_flags(text))
        print(program, "OK", flush=True)


def _resources() -> None:
    from scriba.app import interface_languages, updates

    for code in interface_languages.CATALOGUES:
        if not isinstance(i18n.translation_for(code), gettext.GNUTranslations):
            raise RuntimeError(f"Missing catalogue: {code}")
    # Unix can load hashed directories lazily at the first handshake.
    context = updates.ssl_context()
    if WINDOWS and not context.cert_store_stats()["x509_ca"]:
        raise RuntimeError("No trusted HTTPS roots")
    print("Catalogues and HTTPS trust store OK", flush=True)
    if WINDOWS:
        from scriba.app import callmute, winaudio  # noqa: F401 - load Core Audio bindings
        # Construct the real COM condition without reading the user's taskbar.
        callmute.Indicator().close()
        print("UI Automation OK", flush=True)


def run() -> None:
    _recording()
    _echo()
    _preview()
    _engines()
    _resources()
