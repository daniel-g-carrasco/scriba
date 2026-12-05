"""Check the shape and formatting of all shipped interface catalogues."""

import importlib.util
from collections import Counter
from pathlib import Path
from string import Formatter
from unittest import TestCase

import _setup

# by its path, as the other tests of the tools: "tools" is a package only
# when the suite starts from the repository's root
_SPEC = importlib.util.spec_from_file_location("compile_po", _setup.ROOT / "tools" / "compile_po.py")
compile_po = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(compile_po)
PRINTF, parse = compile_po.PRINTF, compile_po.parse

PO = Path(__file__).resolve().parents[1] / "po"


def entries(path):
    return [entry for entry in parse(path.read_text(encoding="utf-8"), path.name) if entry["msgid"]]


def key(entry):
    return entry.get("msgctxt"), entry["msgid"], entry.get("msgid_plural")


def placeholders(text):
    fields = Counter(
        (field, spec, conversion)
        for _, field, spec, conversion in Formatter().parse(text)
        if field is not None
    )
    return fields, Counter(PRINTF.findall(text))


class CatalogueIntegrityTest(TestCase):
    def test_every_catalogue_matches_the_reference_and_preserves_format_fields(self):
        expected = Counter(map(key, entries(PO / "it.po")))
        for path in sorted(PO.glob("*.po")):
            catalogue = entries(path)
            with self.subTest(catalogue=path.name):
                self.assertEqual(Counter(map(key, catalogue)), expected)
            for entry in catalogue:
                with self.subTest(catalogue=path.name, message=entry["msgid"]):
                    self.assertFalse(entry["fuzzy"])
                    if "msgid_plural" in entry:
                        forms = (("msgid", "msgstr[0]"), ("msgid_plural", "msgstr[1]"))
                    else:
                        forms = (("msgid", "msgstr"),)
                    for source, target in forms:
                        self.assertTrue(entry.get(target, "").strip(), target)
                        self.assertEqual(placeholders(entry[source]), placeholders(entry[target]))
