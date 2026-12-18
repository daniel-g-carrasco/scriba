#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Exercise the notice gate with real in-memory archives, no network or pacman."""

import hashlib
import io
import json
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import _setup

sys.path.insert(0, str(_setup.ROOT / "tools"))
try:
    import avvisi_msys2 as notices
finally:
    sys.path.pop(0)

ms = notices.ms
BASE = "mingw-w64-demo"
PACKAGE = ms.PREFIX + "demo"
OLD = b"license=('spdx:MIT')\n"
TEXT = b"Permission to use.\n"


def digest(data):
    return hashlib.sha256(data).hexdigest()


def archive(files):
    data = io.BytesIO()
    with tarfile.open(fileobj=data, mode="w:gz") as tar:
        for name, raw in files.items():
            entry = tarfile.TarInfo(name)
            entry.size = len(raw)
            tar.addfile(entry, io.BytesIO(raw))
    return data.getvalue()


class NoticeTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.folder = self.root / "LICENSES/upstream/demo"
        self.old = self.root / "old.tar"
        self.old.write_bytes(archive({BASE + "/PKGBUILD": OLD}))
        self.source = self.root / "new.tar"
        self.binary = self.root / "binary.tar"
        self.output = self.root / "output"
        self.target = self.output / "LICENSES/upstream/demo/versions/2.0-1"
        for version in ("1.9-1", "1.10-1"):
            folder = self.folder / "versions" / version
            folder.mkdir(parents=True)
            data = TEXT if version == "1.10-1" else b"older license"
            (folder / "COPYING").write_bytes(data)
            proof = dict(schema_version=1, package=PACKAGE, base=BASE, version=version,
                         source_archive_sha256=ms.sha256(self.old), recipe_sha256=digest(OLD),
                         files=[dict(file="COPYING", sha256=digest(data),
                                     source_member=f"{BASE}/demo.tar.gz!/demo-{version[:-2]}/COPYING")])
            (folder / notices.RECEIPT).write_text(json.dumps(proof), encoding="utf-8")

    def build(self, *, license_id="MIT", text=TEXT, checksum=None, binary_hash=None, declared=None):
        payload = archive({"demo-2.0/COPYING": text})
        checksum = checksum or digest(payload)
        recipe = (f'license=("spdx:{license_id}")\nsource=("demo.tar.gz"{{,.asc}})\n'
                  f"sha256sums=(\n '{checksum}' # payload\n 'SKIP')\n").encode()
        info = (f"pkgbase = {BASE}\npkgver = 2.0\npkgrel = 1\npkgname = {PACKAGE}\n"
                f"source = demo.tar.gz\nsource = demo.tar.gz.asc\nsha256sums = {declared or checksum}\n"
                "sha256sums = SKIP\n")
        self.source.write_bytes(archive({BASE + "/PKGBUILD": recipe, BASE + "/.SRCINFO": info.encode(),
                                         BASE + "/demo.tar.gz": payload, BASE + "/demo.tar.gz.asc": b"signature"}))
        meta = f"pkgname = {PACKAGE}\npkgbase = {BASE}\npkgver = 2.0-1\n"
        self.binary.write_bytes(archive({".PKGINFO": meta.encode(), ".BUILDINFO": (
            meta + f"pkgbuild_sha256sum = {binary_hash or digest(recipe)}\n").encode()}))
        with (mock.patch.object(notices, "signed", side_effect=[(self.source, "A"*40), (self.binary, "B"*40),
                                                               (self.old, "C"*40)]),
              mock.patch.object(notices, "executable", return_value="unused")):
            notices.prepare(self.root, self.root / "cache", "demo", BASE, "2.0-1", output=self.output)
        return payload, recipe

    def test_receipt_and_original_bytes_for_a_whitespace_only_change(self):
        text = b"Permission  to\r\nuse.\r\n"
        payload, recipe = self.build(text=text)
        self.assertFalse((self.folder / "versions/2.0-1").exists())
        self.assertEqual((self.target / "COPYING").read_bytes(), text)
        member = BASE + "/demo.tar.gz"
        expected = dict(schema_version=1, package=PACKAGE, version="2.0-1", base=BASE,
                        source_url=notices.REPO + "/sources/new.tar", source_archive_sha256=ms.sha256(self.source),
                        source_signature_fingerprint="A"*40, recipe_sha256=digest(recipe),
                        binary_url=notices.REPO + "/ucrt64/binary.tar", binary_archive_sha256=ms.sha256(self.binary),
                        binary_signature_fingerprint="B"*40, payloads=[
                            dict(source="demo.tar.gz", member=member, sha256=digest(payload), status="verified"),
                            dict(source="demo.tar.gz.asc", member=member + ".asc", sha256=digest(b"signature"),
                                 status="skipped")],
                        files=[dict(file="COPYING", sha256=digest(text), source_member=member + "!/demo-2.0/COPYING")])
        self.assertEqual((self.target / notices.RECEIPT).read_bytes(), (json.dumps(expected, indent=2) + "\n").encode())
        with self.assertRaises(FileExistsError):
            self.build()

    def test_no_files_are_published_after_failed_checks_or_a_license_change(self):
        cases = [({"license_id": "Apache-2.0"}, "SPDX"), ({"text": b"Permission denied."}, "text changed"),
                 ({"checksum": "0"*64}, "checksum mismatch"), ({"declared": "0"*64}, "differ from SRCINFO"),
                 ({"binary_hash": "0"*64}, "signed binary"), ({"checksum": "SKIP"}, "unverified source")]
        for args, reason in cases:
            with self.subTest(args=args), self.assertRaisesRegex(ms.SourceError, reason):
                self.build(**args)
            self.assertFalse(self.target.exists())

    def test_recipe_arrays_are_literal_and_never_executed(self):
        self.assertEqual(notices.licenses('license=("spdx:MIT OR BSD-2-Clause" spdx:ISC)'),
                         ["ISC", "MIT OR BSD-2-Clause"])
        for bad in ("", "license=($unknown)", "license=($(false))", "license=(MIT)\nlicense+=(GPL)"):
            with self.assertRaises(ms.SourceError):
                notices.licenses(bad)

    def test_both_success_status_and_valid_signature_are_required(self):
        valid = "[GNUPG:] VALIDSIG " + "A"*40
        for code, output in [(1, valid), (0, ""), (0, valid + "\n[GNUPG:] BADSIG x")]:
            with (mock.patch.object(ms, "download", return_value=self.old),
                  mock.patch.object(notices, "executable", return_value="gpg"),
                  mock.patch.object(notices.subprocess, "run", return_value=mock.Mock(returncode=code, stdout=output)),
                  self.assertRaises(ms.SourceError)):
                notices.signed("https://example.invalid/archive", self.root)
