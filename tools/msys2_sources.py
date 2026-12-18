#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Read signed MSYS2 inputs without executing package scripts or extracting arbitrary paths."""

import contextlib
import hashlib
import os
import posixpath
import re
import shutil
import subprocess
import tarfile
import tempfile
import urllib.parse
import urllib.request
from pathlib import Path, PurePosixPath

PREFIX = "mingw-w64-ucrt-x86_64-"
ALGORITHMS = {"sha256sums": "sha256", "sha512sums": "sha512", "b2sums": "blake2b",
              "sha1sums": "sha1", "md5sums": "md5", "sha224sums": "sha224", "sha384sums": "sha384"}
MAX_METADATA = 4 << 20
MAX_UNPACKED = 32 << 30


class SourceError(Exception):
    """Missing or unverifiable input: collection must not substitute another version."""


def sha256(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        while chunk := stream.read(1 << 20):
            digest.update(chunk)
    return digest.hexdigest()


def safe_member(name):
    if not isinstance(name, str) or not name or "\\" in name or "\0" in name or ":" in name:
        raise SourceError("unsafe archive or bundle path")
    if name.startswith("/") or re.match(r"^[A-Za-z]:", name) or ".." in name.split("/"):
        raise SourceError("unsafe archive or bundle path")
    clean = str(PurePosixPath(name))
    if clean == ".":
        raise SourceError("empty archive or bundle path")
    return clean


def safe_name(name):
    if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9+_.~@-]*", name):
        raise SourceError("invalid package name or version")
    return name


def safe_version(version):
    if not isinstance(version, str):
        raise SourceError("invalid package version")
    plain = version
    if ":" in version:
        epoch, plain = version.split(":", 1)
        if not epoch.isdecimal():
            raise SourceError("invalid package epoch")
    safe_name(plain)
    return version


def archive_version(version):
    safe_version(version)
    if ":" in version:
        epoch, version = version.split(":", 1)
        if not epoch.isdecimal() or not version:
            raise SourceError("invalid package epoch")
    return version


def fields(text):
    result = {}
    for line in text.splitlines():
        if line.strip() and not line.lstrip().startswith("#"):
            key, separator, value = line.strip().partition(" = ")
            if separator:
                result.setdefault(key, []).append(value)
    return result


def single(data, key):
    values = data.get(key, [])
    if len(values) != 1:
        raise SourceError(f"metadata needs exactly one {key}")
    return values[0]


@contextlib.contextmanager
def archive_reader(path, zstd=None):
    path = Path(path)
    process = None
    with tempfile.TemporaryFile() as errors:
        try:
            if path.suffix == ".zst":
                executable = zstd or shutil.which("zstd")
                if not executable:
                    raise SourceError("zstd is required to read .zst archives")
                process = subprocess.Popen([str(executable), "-q", "-d", "-c", str(path)],
                                           stdout=subprocess.PIPE, stderr=errors)
                stream = process.stdout
            else:
                stream = path.open("rb")
            try:
                with tarfile.open(fileobj=stream, mode="r|*") as archive:
                    yield archive
                # tar stops at its end marker; the record padding after it may
                # still be in the pipe. Closing early makes zstd fail on a
                # broken pipe, so read to the end as collect_sources.py does.
                if process is not None:
                    while stream.read(1 << 16):
                        pass
            finally:
                stream.close()
            if process is not None and process.wait() != 0:
                raise SourceError(f"cannot decompress {path.name}")
        except (tarfile.TarError, EOFError) as error:
            raise SourceError(f"invalid archive {path.name}: {type(error).__name__}") from error
        finally:
            if process is not None and process.poll() is None:
                process.terminate()
                process.wait()


def scan_archive(path, wanted=(), source=False, zstd=None):
    """Read metadata and selected file hashes; never materialise tar members."""
    records, texts, algorithms, total = {}, {}, ({"sha256", *ALGORITHMS.values()} if source else {"sha256"}), 0
    with archive_reader(path, zstd) as archive:
        for member in archive:
            name = safe_member(member.name)
            if name in records:
                raise SourceError(f"duplicate archive member: {name}")
            total += member.size
            if total > MAX_UNPACKED:
                raise SourceError("archive exceeds uncompressed size limit")
            record = {"size": member.size, "type": "directory" if member.isdir() else "other"}
            records[name] = record
            if member.issym() or member.islnk():
                target = member.linkname
                if "\\" in target or target.startswith("/") or re.match(r"^[A-Za-z]:", target):
                    raise SourceError("unsafe archive link")
                combined = (str(PurePosixPath(name).parent / target) if member.issym() else target)
                safe_member(posixpath.normpath(combined))
                record.update(type="link", target=target)
                continue
            if not member.isfile():
                if not member.isdir():
                    raise SourceError("unsupported special archive member")
                continue
            record["type"] = "file"
            metadata = PurePosixPath(name).name in (".PKGINFO", ".BUILDINFO", ".SRCINFO", "PKGBUILD")
            hashed = metadata or name in wanted or source
            if not hashed:
                continue
            if metadata and member.size > MAX_METADATA:
                raise SourceError("archive metadata exceeds size limit")
            digest = {algorithm: hashlib.new(algorithm) for algorithm in algorithms}
            pieces = []
            stream = archive.extractfile(member)
            if stream is None:
                raise SourceError("missing archive member data")
            with stream:
                while chunk := stream.read(1 << 20):
                    for hasher in digest.values():
                        hasher.update(chunk)
                    if metadata:
                        pieces.append(chunk)
            record["hashes"] = {key: value.hexdigest() for key, value in digest.items()}
            if metadata:
                texts[name] = b"".join(pieces)
                if name.endswith("/.SRCINFO"):
                    info = fields(texts[name].decode("utf-8"))
                    algorithms.update(ALGORITHMS[key] for key in ALGORITHMS if key in info)
    return records, texts


def source_filename(value):
    alias, separator, url = value.partition("::")
    if separator:
        name = safe_member(alias)
    else:
        url = value
        parsed = urllib.parse.urlsplit(url)
        name = safe_member(urllib.parse.unquote(PurePosixPath(parsed.path).name) if parsed.scheme else value)
    return name, url


def source_payloads(base, info, records):
    payloads = []
    for suffix in ("", "_x86_64"):
        declared = info.get("source" + suffix, [])
        checksums = {algorithm: info[key + suffix] for key, algorithm in ALGORITHMS.items() if key + suffix in info}
        if any(len(values) != len(declared) for values in checksums.values()):
            raise SourceError("source and checksum counts differ")
        for index, value in enumerate(declared):
            filename, url = source_filename(value)
            expected = {algorithm: values[index] for algorithm, values in checksums.items()}
            if not expected:
                raise SourceError("source has no declared checksum")
            vcs = urllib.parse.urlsplit(url).scheme.split("+", 1)[0] in ("git", "hg", "svn", "bzr", "fossil")
            candidates = [f"{base}/{filename}"]
            if vcs:
                candidates += [f"{base}/{filename.removesuffix('.git')}", f"{base}/{filename}.git"]
                material = [name for name in records if any(name == candidate or name.startswith(candidate + "/")
                                                           for candidate in candidates)]
                if not material:
                    raise SourceError(f"missing VCS material: {filename}")
                fragment = urllib.parse.parse_qs(urllib.parse.urlsplit(url).fragment)
                revision = next(iter(fragment.get("commit", fragment.get("tag", fragment.get("branch", [])))), "")
                payloads.append({"source": value, "status": "vcs_unchecked", "revision": revision,
                                 "members": material[:20], "member_count": len(material), "checksums": expected})
                continue
            record = records.get(candidates[0])
            if record is None or record.get("type") != "file":
                raise SourceError(f"missing declared source: {filename}")
            if not record.get("hashes"):
                raise SourceError(f"source checksum unavailable for nested member: {filename}")
            checked = {}
            for algorithm, checksum in expected.items():
                if checksum == "SKIP":
                    continue
                got = record["hashes"].get(algorithm)
                if got is None or got != checksum:
                    raise SourceError(f"source checksum mismatch: {filename} ({algorithm})")
                checked[algorithm] = got
            payloads.append({"source": value, "file": candidates[0], "status": "verified" if checked else "skipped",
                             "checksums": expected, "verified_hashes": checked, "sha256": record["hashes"]["sha256"]})
    if not payloads:
        raise SourceError("SRCINFO declares no source payloads")
    return payloads


def binary_metadata(texts, entry):
    pkg = texts.get(".PKGINFO", texts.get("./.PKGINFO"))
    build = texts.get(".BUILDINFO", texts.get("./.BUILDINFO"))
    if pkg is None or build is None:
        raise SourceError("binary package is missing PKGINFO or BUILDINFO")
    info, build_info = fields(pkg.decode("utf-8")), fields(build.decode("utf-8"))
    if single(info, "pkgname") != entry["package"] or single(build_info, "pkgname") != entry["package"]:
        raise SourceError("binary package name differs from inventory")
    if single(info, "pkgver") != entry["version"] or single(build_info, "pkgver") != entry["version"]:
        raise SourceError("binary package version differs from inventory")
    base = safe_name(single(info, "pkgbase"))
    if entry.get("base", base) != base or single(build_info, "pkgbase") != base:
        raise SourceError("binary pkgbase differs from inventory")
    recipe_hash = single(build_info, "pkgbuild_sha256sum")
    if not re.fullmatch(r"[0-9a-f]{64}", recipe_hash):
        raise SourceError("invalid binary PKGBUILD hash")
    return base, recipe_hash, pkg, build


def signature_fingerprint(output, returncode):
    bad = re.search(r"\[GNUPG:\] (?:BADSIG|ERRSIG|REVKEYSIG|EXPSIG|EXPKEYSIG|NO_PUBKEY)\b", output)
    valid = re.findall(r"^\[GNUPG:\] VALIDSIG ([0-9A-Fa-f]{40,64})\b", output, re.MULTILINE)
    if returncode or bad or not valid:
        raise SourceError("archive signature could not be verified")
    return valid[0].upper()


def download(url, destination, max_bytes=4 << 30):
    destination = Path(destination)
    if destination.is_file():
        return destination
    destination.parent.mkdir(parents=True, exist_ok=True)
    request = urllib.request.Request(url, headers={"User-Agent": "MSYS2-source-collector"})
    fd, partial = tempfile.mkstemp(prefix="source-download-", dir=destination.parent)
    try:
        with os.fdopen(fd, "wb") as out, urllib.request.urlopen(request, timeout=60) as response:
            total = 0
            while chunk := response.read(1 << 20):
                total += len(chunk)
                if total > max_bytes:
                    raise SourceError("download exceeds size limit")
                out.write(chunk)
        # A hard link claims a new name atomically; never replace an existing file.
        try:
            os.link(partial, destination)
        except FileExistsError:
            pass
    finally:
        Path(partial).unlink(missing_ok=True)
    return destination
