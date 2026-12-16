#!/usr/bin/env python3
"""Whisper models of the user's own: the ggml file read as whisper.cpp
reads it, refused with a sentence when it cannot be used, Fast in its place
for the work, its speeds kept under its own name, the settings that keep it
and the Hugging Face file it can come from. Small made-up ggml files, no
network, no window."""

import hashlib
import io
import json
import os
import struct
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import _setup  # noqa: F401
from fake_engines import ggml_file, ggml_model

from scriba.app import backend, config, custom_models, jobs, models
from scriba.app.config import Config
from scriba.core import ggml

class GgmlTest(unittest.TestCase):
    def read(self, data: bytes) -> ggml.Header:
        return ggml.read(io.BytesIO(data), len(data))

    def test_a_whole_model_is_read_with_its_shape_and_its_tensors_counted(self):
        header = self.read(ggml_model())
        self.assertEqual((header.mels, header.audio_layers, header.text_layers, header.tensors), (80, 1, 1, 50))
        self.assertTrue(header.multilingual)
        self.assertEqual(header.weights, "f16")

    def test_english_only_is_told_by_its_vocabulary_and_128_mel_bands_are_whisper_s_too(self):
        self.assertFalse(self.read(ggml_model(vocabulary=51864)).multilingual)
        self.assertEqual(self.read(ggml_model(mels=128)).mels, 128)

    def test_the_quantisation_version_above_the_type_is_left_out_of_the_weights_name(self):
        self.assertEqual(self.read(ggml_model(ftype=2008)).weights, "q5_0")

    def test_a_file_cut_short_is_told_wherever_it_was_cut(self):
        data = ggml_model()
        for cut in (30, 300, len(data) - 1, len(data) - 30):
            with self.subTest(cut=cut), self.assertRaises(ggml.NotWhisper) as caught:
                self.read(data[:cut])
            self.assertEqual(caught.exception.kind, "truncated")

    def test_tensors_more_or_fewer_than_the_layers_ask_for_are_refused_as_whisper_cpp_does(self):
        for tensors, kind in ((49, "truncated"), (51, "damaged")):
            with self.subTest(tensors=tensors), self.assertRaises(ggml.NotWhisper) as caught:
                self.read(ggml_model(tensors=tensors))
            self.assertEqual(caught.exception.kind, kind)

    def test_a_tensor_whisper_cpp_does_not_know_is_refused_though_the_count_is_right(self):
        # the fourth review: tensors named t0, t1... in the right number,
        # which whisper-cli refuses (exit 3, "unknown tensor 't0'")
        count = len(ggml.tensor_names(1, 1))
        with self.assertRaises(ggml.NotWhisper) as caught:
            self.read(ggml_model(names=[f"t{n}" for n in range(count)]))
        self.assertEqual(caught.exception.kind, "damaged")
        self.assertIn("'t0'", str(caught.exception))
        twice = list(ggml.tensor_names(1, 1))
        twice[-1] = twice[0]
        with self.assertRaisesRegex(ggml.NotWhisper, "twice"):
            self.read(ggml_model(names=twice))

    def test_huge_counts_in_a_small_file_are_refused_at_once_without_listing_names(self):
        # the fifth review: the names were made from the header's counts
        # before knowing they fit in the file
        import time
        for layers in (90_000, 64 + 1):
            data = ggml_model(layers=1, text_layers=1)
            huge = data[:4] + struct.pack("<11i", 51865, 1500, 384, 6, layers, 448, 384, 6, layers, 80, 1) + data[48:]
            began = time.perf_counter()
            with self.subTest(layers=layers), mock.patch.object(
                    ggml, "tensor_names", side_effect=AssertionError("names listed before the size was checked")),                     self.assertRaises(ggml.NotWhisper) as caught:
                self.read(huge)
            self.assertIn(caught.exception.kind, ("damaged", "truncated"))
            self.assertLess(time.perf_counter() - began, 0.5)

    def test_the_names_are_those_of_the_layers_whisper_cpp_builds(self):
        names = ggml.tensor_names(32, 4)
        self.assertEqual(len(names), 587)                        # large-v3-turbo's file, counted on 05/12/2026
        self.assertIn("decoder.blocks.3.cross_attn.key.weight", names)
        self.assertNotIn("decoder.blocks.4.mlp.0.weight", names)

    def test_mel_bands_other_than_whisper_s_are_damage(self):
        with self.assertRaises(ggml.NotWhisper) as caught:
            self.read(ggml_model(mels=100))
        self.assertEqual(caught.exception.kind, "damaged")

    def test_other_formats_are_told_apart_by_their_first_bytes(self):
        safetensors = struct.pack("<Q", 50) + b'{"__metadata__":{}}'
        for start, kind in ((b"GGUF\3\0\0\0" + b"\0" * 8, "gguf"), (b"PK\3\4" + b"\0" * 12, "checkpoint"),
                            (safetensors, "checkpoint"), (b"\x80\x02}q\0" + b"\0" * 11, "checkpoint"),
                            (b"<html>" + b"\0" * 10, "unknown")):
            with self.subTest(kind=kind):
                self.assertEqual(ggml.kind_of(start), kind)
                with self.assertRaises(ggml.NotWhisper) as caught:
                    ggml.read_header(io.BytesIO(start))
                self.assertEqual(caught.exception.kind, kind)

    def test_the_memory_estimate_grows_with_the_file_and_the_decoder(self):
        small, turbo = self.read(ggml_model()), self.read(ggml_model(text_layers=4, layers=4))
        self.assertGreater(small.memory(200_000_000), 200_000_000)
        self.assertGreater(turbo.memory(10), small.memory(10))


class CustomTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(__import__("shutil").rmtree, self.tmp, True)

    def model_file(self, name="whisper-it.bin", **kwargs) -> Path:
        path = self.tmp / name
        path.write_bytes(ggml_model(**kwargs))
        return path

    def test_a_file_of_the_user_s_is_kept_by_its_hash_and_named_by_its_stem(self):
        path = self.model_file()
        custom = custom_models.from_file(path)
        sha = hashlib.sha256(path.read_bytes()).hexdigest()
        self.assertEqual((custom.id, custom.name, custom.sha256, custom.size, custom.url),
                         ("custom-" + sha[:12], "whisper-it", sha, path.stat().st_size, ""))
        self.assertEqual(custom_models.Custom.from_json(custom.to_json()), custom)

    def test_a_file_that_is_no_model_is_refused_with_a_sentence(self):
        broken = self.tmp / "broken.bin"
        broken.write_bytes(ggml_model()[:-100])
        with self.assertRaises(custom_models.Unusable) as caught:
            custom_models.from_file(broken)
        self.assertIn("cut short", str(caught.exception))
        gguf = self.tmp / "model.gguf"
        gguf.write_bytes(b"GGUF" + b"\0" * 100)
        with self.assertRaises(custom_models.Unusable) as caught:
            custom_models.from_file(gguf)
        self.assertIn("GGUF", str(caught.exception))

    def test_before_each_use_the_file_is_checked_again_with_the_language(self):
        english = custom_models.from_file(self.model_file("tiny.en.bin", vocabulary=51864))
        self.assertEqual(custom_models.usable(english, "en").mels, 80)
        for language in ("it", "auto"):
            with self.subTest(language=language), self.assertRaises(custom_models.Unusable) as caught:
                custom_models.usable(english, language)
            self.assertIn("English only", str(caught.exception))
        custom = custom_models.from_file(self.model_file())
        import threading
        from scriba.app.task import Cancelled
        stop = threading.Event()
        stop.set()
        with self.assertRaises(Cancelled):
            custom_models.usable(custom, "it", stop)
        data = bytearray(Path(custom.path).read_bytes())
        data[-1] ^= 1
        Path(custom.path).write_bytes(data)
        with self.assertRaisesRegex(custom_models.Unusable, "changed since it was added"):
            custom_models.usable(custom, "it")
        Path(custom.path).write_bytes(ggml_model() + b"\0")
        with self.assertRaisesRegex(custom_models.Unusable, "changed since it was added"):
            custom_models.usable(custom, "it")
        Path(custom.path).unlink()
        with self.assertRaisesRegex(custom_models.Unusable, "not there any more"):
            custom_models.usable(custom, "it")

    def test_a_model_of_a_real_size_is_walked_to_its_end_and_its_memory_counted_from_it(self):
        path = self.tmp / "large.bin"
        size = ggml_file(path, 500_000_000, layers=32, text_layers=4, mels=128)
        header = custom_models.inspect(path)
        self.assertEqual((header.size, header.lighter_decoder, path.stat().st_size), ("large", True, size))
        self.assertGreater(header.memory(size), size)

    def test_the_description_says_shape_bands_languages_weights_and_memory(self):
        text = custom_models.describe(ggml.read(io.BytesIO(data := ggml_model(mels=128, ftype=8, text_layers=1,
                                                                              layers=1)), len(data)), 500_000_000)
        self.assertIn("128 mel", text)
        self.assertIn("multilingual", text)
        self.assertIn("q5_0", text)
        self.assertIn("GB", text)


class DeletionTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(__import__("shutil").rmtree, self.tmp, True)
        self.folder = self.tmp / "models"
        self.folder.mkdir()

    def custom(self, path: Path) -> custom_models.Custom:
        sha = "a" * 64
        return custom_models.Custom(custom_models.identifier(sha), "whisper-it", str(path), sha, 4,
                                    f"https://huggingface.co/owner/whisper-it/resolve/{'c' * 40}/m.bin")

    def test_a_downloaded_model_and_its_part_go_from_the_models_folder(self):
        path = self.folder / "custom-aaaaaaaaaaaa-m.bin"
        part = path.with_name(path.name + models.PART_SUFFIX)
        path.write_bytes(b"made")
        part.write_bytes(b"up")
        custom_models.delete_download(self.custom(path), self.folder)
        self.assertEqual((path.exists(), part.exists()), (False, False))

    def test_a_file_outside_the_models_folder_is_never_deleted_whatever_the_settings_say(self):
        # a configuration restored with an address and a file of the user's
        mine = self.tmp / "Documents" / "custom-aaaaaaaaaaaa-m.bin"
        mine.parent.mkdir()
        mine.write_bytes(b"mine")
        for path in (mine, self.folder / ".." / "Documents" / mine.name, self.folder / "someone-else.bin"):
            with self.subTest(path=path), self.assertRaises(custom_models.Unusable) as caught:
                custom_models.delete_download(self.custom(path), self.folder)
            self.assertIn("not deleted", str(caught.exception))
        self.assertTrue(mine.is_file())

    def test_a_link_in_the_models_folder_is_not_followed_nor_deleted(self):
        target = self.tmp / "mine.bin"
        target.write_bytes(b"mine")
        link = self.folder / "custom-aaaaaaaaaaaa-m.bin"
        try:
            os.symlink(target, link)
        except (OSError, NotImplementedError) as e:
            self.skipTest(f"no symbolic links here: {e}")
        with self.assertRaises(custom_models.Unusable):
            custom_models.delete_download(self.custom(link), self.folder)
        self.assertTrue(target.is_file() and link.is_symlink())


class SettingsTest(unittest.TestCase):
    def custom(self, sha="a" * 64, name="Whisper IT"):
        return custom_models.Custom(custom_models.identifier(sha), name, "/m/x.bin", sha, 1000).to_json()

    def test_an_older_file_gains_an_empty_list_of_custom_models(self):
        data = config.migrate({"version": 2, "quality": "large"})
        self.assertEqual((data["custom_models"], data["quality"], data["version"]), ([], "large", config.CONFIG_VERSION))
        self.assertEqual(Config.from_json(data).custom_models, [])

    def test_the_custom_models_are_kept_only_as_they_should_be(self):
        cfg = Config.from_json({"version": config.CONFIG_VERSION, "custom_models": [self.custom()]})
        self.assertEqual(custom_models.entries(cfg.custom_models)[0].name, "Whisper IT")
        for wrong in ([self.custom(), self.custom()], [{**self.custom(), "id": "custom-bbbbbbbbbbbb"}],
                      [{**self.custom(), "size": "1000"}], ["x"]):
            with self.subTest(wrong=wrong), self.assertRaises(ValueError):
                Config.from_json({"version": config.CONFIG_VERSION, "custom_models": wrong})

    def test_the_choices_are_the_catalogue_s_then_the_user_s(self):
        self.assertEqual([key for key, _name in custom_models.choices([self.custom()])],
                         ["turbo", "large", "custom-aaaaaaaaaaaa"])

    def test_the_request_takes_the_custom_model_chosen_and_fast_for_one_that_is_gone(self):
        cfg = Config(quality="custom-aaaaaaaaaaaa", custom_models=[self.custom()])
        request = backend.request_for(cfg, Path("r.mka"), None, False)
        self.assertEqual((request.model, request.custom.name), ("custom-aaaaaaaaaaaa", "Whisper IT"))
        self.assertEqual(jobs.model_label(request), "Whisper IT")
        cfg.custom_models = []
        request = backend.request_for(cfg, Path("r.mka"), None, False)
        self.assertEqual((request.model, request.custom, jobs.model_label(request)), ("turbo", None, "large-v3-turbo"))


class WorkTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(__import__("shutil").rmtree, self.tmp, True)

    def request(self, **model):
        path = self.tmp / "whisper-it.bin"
        path.write_bytes(ggml_model(**model))
        custom = custom_models.from_file(path)
        return jobs.Request(Path("r.mka"), model=custom.id, custom=custom)

    def test_a_usable_custom_model_is_kept_and_needs_no_catalogue_whisper(self):
        request = self.request()
        self.assertEqual(jobs.usable_model(request, self.tmp), (request, []))
        self.assertNotIn(models.WHISPER_TURBO, jobs.needed_models(request))

    def test_one_that_cannot_be_used_gives_way_to_fast_and_says_why(self):
        request = self.request(vocabulary=51864)
        with mock.patch.object(models, "present", return_value=True), mock.patch.object(jobs, "complain"):
            used, notes = jobs.usable_model(request, self.tmp)
        self.assertEqual((used.model, used.custom), ("turbo", None))
        self.assertIn("English only", notes[0])
        self.assertIn("Fast model in its place", notes[0])

    def test_without_fast_to_stand_in_the_work_stops_with_both_reasons(self):
        request = self.request(vocabulary=51864)
        with mock.patch.object(jobs, "complain"), self.assertRaisesRegex(jobs.Failure, "Fast model.*not downloaded"):
            jobs.usable_model(request, self.tmp)

    def test_a_custom_model_keeps_its_own_speeds_and_never_takes_another_s(self):
        request = self.request()
        speeds = {jobs.speed_key("turbo", "cpu"): 10.0}
        self.assertEqual(jobs.model_speed(request.model, "cpu", speeds), (None, False))
        self.assertTrue(jobs.first_estimate(request, "cpu", speeds))
        speeds[jobs.speed_key(request.model, "cpu")] = 4.0
        self.assertEqual(jobs.model_speed(request.model, "cpu", speeds), (4.0, True))
        self.assertAlmostEqual(jobs.estimated_seconds(400, request, "cpu", speeds), 100.0)


class FakeResponse(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


class FakeOpener:
    """Hugging Face as far as resolve() asks: the repository's description
    and the first bytes of a file."""

    def __init__(self, files: dict[str, bytes], licence="mit"):
        self.files, self.asked = files, []
        self.description = {"sha": "c" * 40, "cardData": {"license": licence}, "siblings": [
            {"rfilename": name, "size": len(data), "lfs": {"sha256": hashlib.sha256(data).hexdigest(),
                                                          "size": max(len(data), custom_models.PEEK)}}
            for name, data in files.items()]}

    def open(self, request, timeout=None):
        url = request.full_url
        self.asked.append((url, request.headers.get("Range")))
        if "/api/models/" in url:
            return FakeResponse(json.dumps(self.description).encode())
        name = url.rsplit("/", 1)[1]
        return FakeResponse(self.files[name][:custom_models.PEEK])


class HuggingFaceTest(unittest.TestCase):
    def test_a_file_is_named_by_its_repository_or_by_its_address(self):
        expected = ("owner/whisper-it", "main", "ggml-model-q5_0.bin")
        for text in ("owner/whisper-it/ggml-model-q5_0.bin", " owner/whisper-it/ggml-model-q5_0.bin ",
                     "https://huggingface.co/owner/whisper-it/resolve/main/ggml-model-q5_0.bin",
                     "https://huggingface.co/owner/whisper-it/blob/main/ggml-model-q5_0.bin?download=true",
                     "huggingface.co/owner/whisper-it/blob/main/ggml-model-q5_0.bin"):
            with self.subTest(text=text):
                self.assertEqual(custom_models.parse_reference(text), expected)
        for text in ("owner/whisper-it", "http://huggingface.co/owner/r/resolve/main/f.bin",
                     "https://example.com/owner/r/resolve/main/f.bin", "owner/r/../f.bin", ""):
            with self.subTest(text=text), self.assertRaises(custom_models.Unusable):
                custom_models.parse_reference(text)

    def test_a_ggml_file_is_fixed_to_its_commit_with_its_hash_and_size_before_its_download(self):
        data = ggml_model() + b"\0" * custom_models.PEEK
        opener = FakeOpener({"ggml-model-q5_0.bin": data})
        custom = custom_models.resolve("owner/whisper-it/ggml-model-q5_0.bin", "/models", opener=opener)
        self.assertEqual(custom.url, f"https://huggingface.co/owner/whisper-it/resolve/{'c' * 40}/ggml-model-q5_0.bin")
        self.assertEqual((custom.name, custom.licence, custom.sha256), ("whisper-it (ggml-model-q5_0)", "mit",
                                                                          hashlib.sha256(data).hexdigest()))
        self.assertEqual(Path(custom.path), Path("/models") / f"{custom.id}-ggml-model-q5_0.bin")
        self.assertEqual(opener.asked[1][1], f"bytes=0-{custom_models.PEEK - 1}")      # its first bytes only
        model = custom.as_model()
        self.assertTrue(models.allowed(model, custom.url))
        self.assertEqual((model.key, model.filename, model.size), (custom.id, Path(custom.path).name, custom.size))

    def test_a_checkpoint_or_a_missing_file_is_refused_before_any_download(self):
        opener = FakeOpener({"model.safetensors": struct.pack("<Q", 50) + b'{"a":1}' + b"\0" * custom_models.PEEK})
        with self.assertRaisesRegex(custom_models.Unusable, "convert it to ggml"):
            custom_models.resolve("owner/whisper-it/model.safetensors", "/models", opener=opener)
        with self.assertRaisesRegex(custom_models.Unusable, "has no file"):
            custom_models.resolve("owner/whisper-it/ggml-model.bin", "/models", opener=opener)


if __name__ == "__main__":
    unittest.main()
