"""Language choices at the configuration and engine boundaries."""

from pathlib import Path
from unittest import TestCase

import _setup  # noqa: F401

from scriba.app import backend, config, interface_languages
from scriba.app.engines import whisper
from scriba.cli import build_parser
from scriba.core import speech_languages


class LanguageTest(TestCase):
    def test_recognises_more_than_italian_and_english(self):
        for code in ("auto", "it", "en", "de", "es", "fr", "pt", "ja"):
            with self.subTest(code=code):
                args = build_parser().parse_args(["transcribe", "sample.wav", "--language", code])
                self.assertEqual(args.language, code)

    def test_keeps_the_existing_default_and_accepts_a_saved_choice(self):
        self.assertEqual(config.Config().speech_language, "it")
        cfg = config.Config(speech_language="pt", language="it")
        request = backend.request_for(cfg, Path("sample.wav"), None, False)
        self.assertEqual(request.language, "pt")

    def test_video_uses_the_spoken_language_metadata(self):
        self.assertEqual(speech_languages.media_code("pt"), "por")
        self.assertEqual(speech_languages.media_code("zh"), "zho")
        self.assertEqual(speech_languages.media_code("auto"), "und")

    def test_every_shipped_interface_language_has_its_catalogue(self):
        root = Path(__file__).resolve().parents[1]
        installed = {path.stem for path in (root / "po").glob("*.po")}
        self.assertEqual(installed | {"en"}, set(interface_languages.LANGUAGES))

    def test_whisper_receives_the_selected_code(self):
        argv = whisper.options_arguments(Path("whisper"), whisper.Options(Path("model"), "fr"),
                                         frozenset(whisper.NEEDED))
        self.assertEqual(argv[argv.index("-l") + 1], "fr")
