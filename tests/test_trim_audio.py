"""First listening samples must arrive while the decoder is still running."""

import io
import subprocess
import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

import _setup  # noqa: F401
from test_engines import fixture_ffmpeg

from scriba.app import waveform


class TrimAudioTest(unittest.TestCase):
    def test_seek_produces_the_first_samples_before_the_decoder_finishes(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "seek.flac"
            rate = waveform.LISTEN_RATE
            start = 10
            duration = 120
            # The start of the file is silent. The decoded samples at the
            # cursor are a tone and the rest will not fit in the pipe.
            signal = f"aevalsrc='if(lt(t,{start}),0,.2*sin(2*PI*440*t))':s={rate}:d={duration}"
            subprocess.run([fixture_ffmpeg(), "-v", "error", "-f", "lavfi", "-i", signal, str(path)], check=True)
            media = waveform.ffmpeg.probe(path)
            with patch.object(waveform.ffmpeg, "probe", side_effect=AssertionError("the tracks are already known")):
                stream = waveform.listening_stream(lambda: (path, media), start, duration)
            decoder = stream.process
            try:
                chunk = stream.read(4096)
                with wave.open(io.BytesIO(chunk), "rb") as wav:
                    first = wav.readframes(rate // 50)
                self.assertEqual(len(first), 2 * (rate // 50))
                self.assertTrue(any(first), "playback must start at the cursor")
                self.assertIsNone(decoder.poll(), "the remaining audio must still be decoding")
                self.assertEqual([p.name for p in Path(folder).iterdir()], [path.name])  # nothing written beside it
            finally:
                stream.close()
            self.assertIsNotNone(decoder.poll())
