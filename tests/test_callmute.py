"""The call's mute from Windows' microphone indicator (core/callmute.py,
app/callmute.py), the stretches it leaves in a recording and what they do
to the transcription (app/jobs.py), with made-up texts and levels: no call,
no microphone opened."""

import contextlib
import io
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

import _setup

from scriba.core import callmute

# the indicator's names read on 2026-11-13, Windows 11 in Italian, with Teams in a call
MUTED_IT = ("Microfono Audio disattivato: Microsoft Teams\nPer attivare o disattivare l'audio, premi TASTO "
            "WINDOWS+ALT+K.\n\nApp che usano il microfono:\nScriba\nMicrosoft Teams")
UNMUTED_IT = ("Microfono Audio riattivato: Microsoft Teams\nPer attivare o disattivare l'audio, premi TASTO "
              "WINDOWS+ALT+K.\n\nApp che usano il microfono:\nScriba\nMicrosoft Teams")


class WordsTest(unittest.TestCase):
    def test_the_two_italian_texts_read_on_windows_11(self):
        self.assertEqual(callmute.state_of(MUTED_IT), callmute.MUTED)
        self.assertEqual(callmute.state_of(UNMUTED_IT), callmute.UNMUTED)

    def test_the_shortcuts_line_does_not_count(self):
        # "disattivare" is in the second line of both: only the first decides
        self.assertEqual(callmute.state_of(UNMUTED_IT.replace("riattivato", "in uso")), callmute.UNKNOWN)

    def test_texts_not_known_change_nothing(self):
        for name in (None, "", "   ", "Rete Esempio\nAccesso a Internet", "Volume Altoparlanti: 42%",
                     "Mikrofon Ton aus: Microsoft Teams", "Microfono in uso: Microsoft Teams",
                     "Microphone in use: Microsoft Teams"):
            self.assertEqual(callmute.state_of(name), callmute.UNKNOWN, name)

    def test_the_english_words_are_a_guess(self):
        self.assertEqual(callmute.state_of("Microphone Muted: Microsoft Teams"), callmute.MUTED)
        self.assertEqual(callmute.state_of("Microphone Unmuted: Microsoft Teams"), callmute.UNMUTED)

    def test_the_indicator_of_build_26100_is_found_past_its_privacy_heading(self):
        # the first line read on 04/12/2026, Windows 11 26100 in Italian, a program that cannot be muted
        # holding the microphone: the indicator is the microphone's, its state unknown
        in_use = "Privacy Microfono in uso da:\nprova.exe"
        self.assertEqual(callmute.microphone_line(in_use), "microfono in uso da:")
        self.assertEqual(callmute.state_of(in_use), callmute.UNKNOWN)
        self.assertEqual(callmute.microphone_line("Privacy\nMicrofono in uso da:"), "microfono in uso da:")
        for other in ("Rete Esempio", "Privacy Posizione in uso da:", "Privacy", "", None):
            self.assertEqual(callmute.microphone_line(other), "", other)
        # the 13/11/2026 texts read as before; the same words past the heading would read the same
        self.assertEqual(callmute.microphone_line(MUTED_IT), "microfono audio disattivato: microsoft teams")
        self.assertEqual(callmute.state_of("Privacy " + MUTED_IT), callmute.MUTED)

    def test_a_failed_reading_keeps_the_last_state_and_no_indicator_is_unknown(self):
        reading = callmute.Reading()
        self.assertEqual(reading.failed(), callmute.UNKNOWN)
        self.assertEqual(reading.read(MUTED_IT), callmute.MUTED)
        self.assertEqual(reading.failed(), callmute.MUTED)
        self.assertEqual(reading.read(UNMUTED_IT), callmute.UNMUTED)
        self.assertEqual(reading.failed(), callmute.UNMUTED)
        self.assertEqual(reading.read(None), callmute.UNKNOWN)      # the call let the microphone go


# the phrases read from Windows 11 26100 in Italian on 06/12/2026 (app/callmute.py, system_phrases)
ITALIAN = callmute.Phrases.of(muted=("Audio disattivato: ",), unmuted=("Audio riattivato: ",),
                              microphone=("Microfono in uso da:", "App che usano il microfono:"))
# a language no table knows, with made-up words: what the system would give
INVENTED = callmute.Phrases.of(muted=("Zon muted:",), unmuted=("Zon unmuted:",),
                               microphone=("Mikra brukt av:", "Apper med mikra:"))
INVENTED_MUTED = "Mikra Zon muted: Microsoft Teams\nTrykk WIN+ALT+K.\n\nApper med mikra:\nMicrosoft Teams"
INVENTED_UNMUTED = INVENTED_MUTED.replace("Zon muted", "Zon unmuted")


class SystemPhrasesTest(unittest.TestCase):
    def test_the_systems_italian_phrases_read_the_texts_measured_on_windows_11(self):
        self.assertEqual(callmute.state_of(MUTED_IT, ITALIAN), callmute.MUTED)
        self.assertEqual(callmute.state_of(UNMUTED_IT, ITALIAN), callmute.UNMUTED)
        self.assertEqual(callmute.state_of("Privacy Microfono in uso da:\nprova.exe", ITALIAN), callmute.UNKNOWN)

    def test_any_language_is_read_with_the_systems_phrases_and_not_without(self):
        self.assertEqual(callmute.state_of(INVENTED_MUTED, INVENTED), callmute.MUTED)
        self.assertEqual(callmute.state_of(INVENTED_UNMUTED, INVENTED), callmute.UNMUTED)
        self.assertEqual(callmute.state_of(INVENTED_MUTED), callmute.UNKNOWN)
        self.assertEqual(callmute.microphone_line(INVENTED_MUTED), "")
        self.assertEqual(callmute.microphone_line(INVENTED_MUTED, INVENTED), "mikra zon muted: microsoft teams")

    def test_a_phrase_is_matched_word_by_word(self):
        # "muted" is inside "unmuted" as letters, not as a word
        self.assertEqual(callmute.state_of(INVENTED_UNMUTED, INVENTED), callmute.UNMUTED)
        self.assertEqual(callmute.state_of(INVENTED_MUTED.replace("Zon muted", "Zon mutedx"), INVENTED),
                         callmute.UNKNOWN)

    def test_another_icon_with_the_mute_words_is_not_the_microphone(self):
        for speaker in ("Altoparlanti: Audio disattivato", "Altoparlanti\nAudio disattivato: 42%"):
            self.assertEqual(callmute.microphone_line(speaker, ITALIAN), "", speaker)
            self.assertEqual(callmute.state_of(speaker, ITALIAN), callmute.UNKNOWN, speaker)

    def test_a_heading_alone_on_its_line_brings_the_next(self):
        name = "Zeg\nMikra brukt av:\nprova.exe"
        self.assertEqual(callmute.microphone_line(name, INVENTED), "zeg mikra brukt av:")
        name = "Zeg\nMikra Zon muted: Microsoft Teams\nApper med mikra:\nMicrosoft Teams"
        self.assertEqual(callmute.state_of(name, INVENTED), callmute.MUTED)

    def test_the_reading_keeps_its_phrases(self):
        reading = callmute.Reading(INVENTED)
        self.assertEqual(reading.read(INVENTED_MUTED), callmute.MUTED)
        self.assertEqual(reading.failed(), callmute.MUTED)
        self.assertEqual(callmute.Phrases.of(muted=("", "  ")), callmute.NO_PHRASES)

    @unittest.skipUnless(_setup.WINDOWS, "Windows only")
    def test_the_real_windows_gives_its_phrases_or_none(self):
        # read only: the strings of the package that draws the notification area, in the language Windows shows
        from scriba.app import callmute as indicator
        indicator.system_phrases.cache_clear()
        phrases = indicator.system_phrases()
        self.assertIsInstance(phrases, callmute.Phrases)
        if phrases != callmute.NO_PHRASES:
            self.assertTrue(phrases.muted and phrases.unmuted and phrases.microphone, phrases)
            self.assertNotEqual(phrases.muted, phrases.unmuted)

    @unittest.skipUnless(_setup.WINDOWS, "Windows only")
    def test_a_windows_without_the_package_falls_back_to_the_tables_said_once(self):
        from scriba.app import callmute as indicator
        indicator.system_phrases.cache_clear()
        try:
            with mock.patch.object(indicator, "_shell_package", side_effect=OSError("no package")),                     mock.patch.object(indicator, "note") as said:
                self.assertEqual(indicator.system_phrases(), callmute.NO_PHRASES)
                self.assertEqual(indicator.system_phrases(), callmute.NO_PHRASES)
            said.assert_called_once()
        finally:
            indicator.system_phrases.cache_clear()


class SpansTest(unittest.TestCase):
    def test_the_stretches_go_into_a_tag_and_back(self):
        spans = ((12.5, 45.0), (78.25, None))
        self.assertEqual(callmute.write_spans(spans), "12.5-45;78.25-")
        self.assertEqual(callmute.read_spans("12.5-45;78.25-"), spans)
        self.assertEqual(callmute.read_spans(""), ())
        self.assertEqual(callmute.read_spans(None), ())
        self.assertEqual(callmute.read_spans("x-3;5-2;7-9"), ((7.0, 9.0),))

    def test_speech_inside_a_mute_is_left_out_and_what_crosses_it_is_cut(self):
        speech = [(1.0, 4.0), (5.0, 8.0), (9.0, 12.0), (20.0, 30.0)]
        muted = ((3.0, 10.0), (25.0, None))
        self.assertEqual(callmute.outside(speech, muted), [(1.0, 3.0), (10.0, 12.0), (20.0, 25.0)])
        self.assertAlmostEqual(callmute.taken(speech, muted), 1 + 3 + 1 + 5)
        self.assertEqual(callmute.outside(speech, ()), speech)
        self.assertEqual(callmute.outside([(2.0, 9.0)], ((4.0, 5.0),)), [(2.0, 4.0), (5.0, 9.0)])


class FakeIndicator:
    """The indicator's names in turn; an OSError where a reading fails."""

    def __init__(self, names, phrases=callmute.NO_PHRASES):
        self.names, self.closed, self.phrases = list(names), False, phrases

    def read(self):
        name = self.names.pop(0) if self.names else None
        if isinstance(name, Exception):
            raise name
        return name

    def close(self):
        self.closed = True


@unittest.skipUnless(_setup.WINDOWS, "Windows only")
class FollowTest(unittest.TestCase):
    def test_each_reading_is_told_and_a_failure_keeps_the_last(self):
        from scriba.app import callmute as indicator
        fake = FakeIndicator([UNMUTED_IT, MUTED_IT, OSError("UIA"), MUTED_IT, UNMUTED_IT, None])
        told, stop = [], threading.Event()

        def heard(state):
            told.append(state)
            if len(told) == 6:
                stop.set()
        indicator.follow(heard, stop, 0.01, lambda: fake)
        self.assertEqual(told, ["unmuted", "muted", "muted", "muted", "unmuted", "unknown"])
        self.assertTrue(fake.closed)

    def test_the_indicator_s_phrases_read_its_states(self):
        from scriba.app import callmute as indicator
        fake = FakeIndicator([INVENTED_MUTED, INVENTED_UNMUTED], INVENTED)
        told, stop = [], threading.Event()

        def heard(state):
            told.append(state)
            if len(told) == 2:
                stop.set()
        indicator.follow(heard, stop, 0.01, lambda: fake)
        self.assertEqual(told, ["muted", "unmuted"])

    def test_ui_automation_that_cannot_open_says_unknown_once(self):
        from scriba.app import callmute as indicator

        def broken():
            raise OSError("no UI Automation")
        told = []
        with mock.patch.object(indicator, "complain") as said:
            followed = indicator.follow(told.append, threading.Event(), 0.01, broken)
        self.assertEqual(told, ["unknown"])
        self.assertFalse(followed)                  # the recorder then says the mute is not followed from here
        said.assert_called_once()

    def test_the_log_keeps_the_operation_and_the_code_of_a_com_failure(self):
        # 18/12/2026, 0.1.25: "opening UI Automation for the call's mute: OSError", nothing to tell the cause by
        from scriba.app import callmute as indicator

        def refused():
            indicator._checked(-2147467259, "CreatePropertyCondition")      # E_FAIL
        with contextlib.redirect_stderr(io.StringIO()) as trace:
            self.assertIsNone(indicator.opened(refused, "opening UI Automation for the call's mute"))
        self.assertIn("opening UI Automation for the call's mute: ComError [CreatePropertyCondition, hresult 0x80004005]",
                      trace.getvalue())

    def test_a_condition_refused_while_ui_automation_starts_is_asked_again(self):
        from scriba.app import callmute as indicator
        self.enterContext(mock.patch.object(indicator, "CONDITION_WAIT_S", 0))
        made = object.__new__(indicator.Indicator)
        made._uia = None
        for refusals, given in ((2, True), (indicator.CONDITION_TRIES, False)):
            answers = [-2147467259] * refusals + [0]
            create = mock.Mock(side_effect=answers)
            with mock.patch.object(indicator, "_method", return_value=create):
                if given:
                    made._property_condition(indicator.UIA_AUTOMATION_ID, indicator._VARIANT())
                    self.assertEqual(create.call_count, 3)
                    continue
                with self.assertRaises(indicator.ComError) as refused:
                    made._property_condition(indicator.UIA_AUTOMATION_ID, indicator._VARIANT())
            self.assertEqual((refused.exception.operation, refused.exception.hresult, create.call_count),
                             ("CreatePropertyCondition", indicator.E_FAIL, indicator.CONDITION_TRIES))

    def test_two_threads_open_ui_automation_at_the_same_moment(self):
        # the recording's two watches: before the fix one opening in two failed with E_FAIL here
        # (CreatePropertyCondition: 0x80004005). No window is looked at: the conditions alone.
        from scriba.app import callmute as indicator
        failed = []

        def open_one(together, closing):
            together.wait()
            try:
                made = indicator.Indicator(callmute.NO_PHRASES)
            except OSError as e:
                failed.append(str(e))
                made = None
            closing.wait()              # both released together: UI Automation starts again the next round
            if made is not None:
                made.close()
        for _round in range(25):
            gates = threading.Barrier(2), threading.Barrier(2)
            threads = [threading.Thread(target=open_one, args=gates) for _ in range(2)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()
        self.assertEqual(failed, [])

    def test_the_real_indicator_reads_without_failing(self):
        # read only: the taskbar's own elements; None when no app uses the microphone now
        from scriba.app import callmute as indicator
        reader = indicator.Indicator()
        try:
            name = reader.read()
        finally:
            reader.close()
        self.assertTrue(name is None or callmute.state_of(name) in (callmute.MUTED, callmute.UNMUTED, callmute.UNKNOWN))


class RecordingTagTest(unittest.TestCase):
    def test_the_microphones_muted_stretches_go_into_the_recording_and_come_back(self):
        from scriba.app import recording
        from scriba.app.engines import ffmpeg
        take = recording.Take("me-1", "me", "Mic", Path("a.flac"), muted=((3.5, 9.0), (20.0, None)))
        other = recording.Take("others-2", "others", "Out", Path("b.flac"))
        argv = recording.join_arguments("ffmpeg", [take, other], "x.mka")
        self.assertIn(f"{ffmpeg.MUTED_TAG}=3.5-9;20-", argv)
        self.assertEqual(sum(1 for a in argv if a.startswith(ffmpeg.MUTED_TAG)), 1)
        probe = ('{"format": {"duration": "30"}, "streams": ['
                 '{"codec_type": "audio", "tags": {"title": "Mic", "SCRIBA_ROLE": "me", '
                 '"SCRIBA_CALL_MUTED": "3.5-9;20-"}},'
                 '{"codec_type": "audio", "tags": {"title": "Out", "SCRIBA_ROLE": "others"}}]}')
        media = ffmpeg.parse_probe(probe)
        self.assertEqual(media.tracks[0].muted, ((3.5, 9.0), (20.0, None)))
        self.assertEqual(media.tracks[1].muted, ())
        self.assertEqual(len(media.roles), 2)

    def test_one_note_per_track_lists_every_muted_interval(self):
        from scriba.app import recording
        take = recording.Take("me-1", "me", "Mic", Path("a.flac"), muted=((65.0, 70.0), (100.0, None)))
        notes = recording.muted_notes([take])
        self.assertEqual(len(notes), 1)
        self.assertIn("from 01:05 to 01:10", notes[0])
        self.assertIn("from 01:40 to the end", notes[0])


class ChainTest(unittest.TestCase):
    """The speech found on the microphone's track inside a muted stretch is
    not given to whisper; the computer's track is not touched."""

    def find(self, role, muted, found_seconds):
        import numpy as np

        from scriba.app import jobs
        from scriba.app.engines import audio, ffmpeg, vad
        part = jobs._Part(ffmpeg.Track(0, "", role, muted))
        part.heard = np.full(audio.RATE * 40, 1000, np.int16)
        rate = audio.RATE
        spans = [(round(s * rate), round(e * rate)) for s, e in found_seconds]
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        with mock.patch.object(vad, "detect", return_value=spans), \
                mock.patch.object(jobs.models, "path_of", return_value="silero.onnx"):
            jobs._find_speech(part, folder / "speech.wav", vad.FOR_SPEECH, None, None, None)
        return part

    def test_the_microphones_speech_while_muted_is_left_out(self):
        part = self.find("me", ((10.0, 20.0),), [(2.0, 5.0), (12.0, 15.0), (18.0, 25.0)])
        heard = [(p.start, p.end) for p in part.pieces]
        self.assertTrue(all(e <= 10.0 or s >= 20.0 for s, e in heard), heard)
        self.assertAlmostEqual(sum(e - s for s, e in heard), 3 + 5, delta=0.05)
        self.assertAlmostEqual(part.left_out, 3 + 2, delta=0.05)

    def test_the_computers_track_and_a_track_without_mutes_are_untouched(self):
        for role, muted in (("others", ((10.0, 20.0),)), ("me", ())):
            part = self.find(role, muted, [(2.0, 5.0), (12.0, 15.0)])
            self.assertAlmostEqual(sum(p.end - p.start for p in part.pieces), 6.0, delta=0.05)
            self.assertEqual(part.left_out, 0.0)


class RecorderTest(unittest.TestCase):
    """The recorder's own pipeline on synthetic tones, the indicator made up."""

    def test_the_muted_stretches_follow_the_indicator_and_the_sound_is_untouched(self):
        from test_recorder import gstreamer, peak, tone_source

        from scriba.app import callmute as indicator
        from scriba.app.engines import ffmpeg
        from scriba.core.devices import INPUT, OUTPUT, Device, Plan
        recorder = gstreamer()
        self.enterContext(mock.patch.object(recorder, "_source", tone_source(recorder)))
        self.enterContext(mock.patch.object(indicator, "EVERY_S", 0.1))
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        plan = Plan(Device("mic", "Tone", INPUT), (Device("out", "Other tone", OUTPUT),), automatic_input=False,
                    automatic_output=False)
        made = recorder.Recorder(plan, folder, "muto", lister=lambda: [plan.input, *plan.outputs])
        names = [UNMUTED_IT] * 8 + [MUTED_IT] * 4 + [OSError("UIA")] * 2 + [MUTED_IT] * 4 + [UNMUTED_IT] * 100
        made.follow_call, made.call_indicator = True, lambda: FakeIndicator(names)
        made.start()
        try:
            end = time.monotonic() + 5
            while not made.snapshot().call_muted and time.monotonic() < end:
                time.sleep(0.05)
            self.assertTrue(made.snapshot().call_muted)
            while made.snapshot().call_muted and time.monotonic() < end:
                time.sleep(0.05)
            self.assertFalse(made.snapshot().call_muted)
            time.sleep(0.3)
        finally:
            takes = made.stop()
        mic = next(t for t in takes if t.role == "me")
        output = next(t for t in takes if t.role == "others")
        (begin, until), = mic.muted
        self.assertAlmostEqual(until - begin, 1.0, delta=0.35)     # ten readings of 0.1 s, the failures kept muted
        self.assertEqual(output.muted, ())
        self.assertEqual(mic.off, ())
        self.assertGreater(peak(mic.path, begin + 0.1, until - begin - 0.2), 0)    # the sound is kept
        self.assertAlmostEqual(ffmpeg.decoded_seconds(mic.path), ffmpeg.decoded_seconds(output.path), delta=0.15)

    def test_no_level_warning_for_the_microphone_while_muted_in_the_call(self):
        from test_recorder import gstreamer

        from scriba.core import levels
        from scriba.core.devices import INPUT, Device, Plan
        recorder = gstreamer()
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        mic = Device("mic", "Tone", INPUT)
        made = recorder.Recorder(Plan(mic, (), automatic_input=False, automatic_output=False), folder, "avviso",
                                 lister=lambda: [mic])
        made._state = "recording"           # not started: no device opened
        made._watch.track("me-1", True)
        t = 0.0
        while t < 30:                       # faint speech, warned about
            made._watch.feed("me-1", t, -48.0 if int(t) % 3 else -66.0, -40.0)
            t += 0.1
        with mock.patch.object(recorder.time, "monotonic", return_value=t):
            self.assertIn(levels.QUIET, [a.kind for a in made.snapshot().alerts])
            made.call_state(callmute.MUTED)
            self.assertNotIn(levels.QUIET, [a.kind for a in made.snapshot().alerts])
            self.assertTrue(made.snapshot().call_muted)
            made.call_state(callmute.UNKNOWN)
            self.assertFalse(made.snapshot().call_muted)


if __name__ == "__main__":
    unittest.main()
