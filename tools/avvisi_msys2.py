#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Prepare reviewed MSYS2 source notices without running PKGBUILD.

python tools/avvisi_msys2.py CHECKOUT WORK SHORT:BASE:VERSION [...]
For CI pass --output DIR to stage a separate LICENSES tree. Only existing
notice families are eligible. No automatic changes to the approved version.
"""

import argparse
import hashlib
import json
import re
import shlex
import shutil
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path, PurePosixPath
from urllib.parse import quote

if __package__:
    from . import msys2_sources as ms
else:
    import msys2_sources as ms

REPO = "https://repo.msys2.org/mingw"
KEYRING = "/etc/pacman.d/gnupg"
RECEIPT = "PROVENANCE.json"


def executable(name):
    if sys.platform == "win32":
        local = Path(sys.prefix).parent / "usr/bin" / (name + ".exe")
        if local.is_file():
            return str(local)
    found = shutil.which(name)
    if found:
        return found
    raise ms.SourceError(f"MSYS2 tool not found: {name}")


def signed(url, work):
    path = ms.download(url, work / url.rsplit("/", 1)[1])
    sig = ms.download(url + ".sig", work / (path.name + ".sig"), max_bytes=1 << 20)
    done = subprocess.run([executable("gpg"), "--batch", "--homedir", KEYRING, "--status-fd", "1",
                           "--verify", str(sig.resolve()), str(path.resolve())],
                          capture_output=True, text=True, errors="replace")
    try:
        return path, ms.signature_fingerprint(done.stdout, done.returncode)
    except ms.SourceError as error:
        raise ms.SourceError(f"{path.name}: {error}") from error


def array(recipe, name):
    """Read literal PKGBUILD arrays only. Never invoke a shell or source a recipe."""
    found = re.findall(rf"(?m)^[ \t]*{re.escape(name)}=\(((?:'[^']*'|\"[^\"]*\"|[^()'\"])*?)\)", recipe)
    if len(found) != 1 or re.search(rf"(?m)^[ \t]*{re.escape(name)}\+=", recipe):
        raise ms.SourceError(f"missing or ambiguous PKGBUILD {name}")
    values = shlex.split(found[0].replace("\\\n", ""), comments=True)
    if not values or any(not item or "$" in item or "\x60" in item for item in values):
        raise ms.SourceError(f"unsupported PKGBUILD {name}")
    return values


def licenses(recipe):
    return sorted(" ".join(item.removeprefix("spdx:").split()) for item in array(recipe, "license"))


def payloads(recipe, info, base, records):
    # .SRCINFO in the same signed archive expands variables, aliases and
    # {,.asc}. Check the literal recipe checksums against that expansion.
    if ms.single(info, "pkgbase") != base:
        raise ms.SourceError("wrong source package")
    for suffix in ("", "_x86_64"):
        if not info.get("source" + suffix):
            continue
        keys = [k + suffix for k in ms.ALGORITHMS if k + suffix in info]
        if not keys or any(array(recipe, key) != info[key] for key in keys):
            raise ms.SourceError("PKGBUILD checksums differ from SRCINFO")
    result = []
    for item in ms.source_payloads(base, info, records):
        if item["status"] != "verified" and not (
                item["status"] == "skipped" and item["file"].endswith((".asc", ".sig"))):
            raise ms.SourceError(f"unverified source: {item['source']}")
        result.append(dict(source=item["source"], member=item["file"], sha256=item["sha256"], status=item["status"]))
    return result


def checked_files(folder, receipt):
    files = []
    for entry in receipt["files"]:
        path = folder / ms.safe_member(entry["file"])
        if not path.is_file() or ms.sha256(path) != entry["sha256"]:
            raise ValueError(f"upstream notice hash mismatch: {path}")
        files.append(path)
    if not files:
        raise ValueError(f"no upstream notice texts: {folder}")
    return files


def latest(folder, package):
    choices = []
    for path in [folder / RECEIPT, *folder.glob("versions/*/" + RECEIPT), *folder.glob("*/" + RECEIPT)]:
        if not path.is_file():
            continue
        data = json.loads(path.read_bytes())
        version = ms.safe_version(data["version"])
        if data["package"] != package or (path.parent != folder and path.parent.name not in
                                         (quote(version, safe=""), version.replace(":", "~"))):
            raise ms.SourceError(f"unexpected notice identity: {path}")
        plain = ms.archive_version(version)
        epoch = int(version.split(":")[0]) if ":" in version else 0
        parts = tuple((1, int(v)) if v.isdigit() else (0, v) for v in re.findall(r"\d+|[A-Za-z]+", plain))
        choices.append(((epoch, parts), path.parent, data))
    if not choices:
        raise ms.SourceError(f"no approved notices for {package}")
    _, previous, data = max(choices, key=lambda x: x[0])
    checked_files(previous, data)
    return previous, data


def source_archive(base, version, work):
    stem = f"{base}-{ms.archive_version(version)}"
    return signed(f"{REPO}/sources/{stem}.src.tar.zst", work / stem)


def approved_licenses(previous, base, work):
    # Historical receipts attest to the recipe hash but omit its license.
    src, _ = source_archive(base, previous["version"], work)
    if ms.sha256(src) != previous.get("source_archive_sha256", previous.get("source_sha256")):
        raise ms.SourceError("approved source archive hash mismatch")
    _, texts = ms.scan_archive(src, zstd=executable("zstd"))
    recipe = texts[f"{base}/PKGBUILD"]
    if "recipe_sha256" in previous and hashlib.sha256(recipe).hexdigest() != previous["recipe_sha256"]:
        raise ms.SourceError("approved PKGBUILD hash mismatch")
    return licenses(recipe.decode("utf-8"))


def read_notices(src, archive, previous, version):
    """Read only regular files from the verified upstream tarball, never links."""
    old = ms.archive_version(previous["version"]).rsplit("-", 1)[0]
    new = ms.archive_version(version).rsplit("-", 1)[0]
    wanted = {}
    for entry in previous["files"]:
        _, sep, inner = entry["source_member"].partition("!/")
        if not sep:
            raise ms.SourceError("unsupported notice origin")
        inner = ms.safe_member(inner.replace(old, new, 1))
        wanted[inner] = ms.safe_member(entry["file"])
    if len(wanted) != len(previous["files"]):
        raise ms.SourceError("duplicate notice path")
    contents = {}
    with ms.archive_reader(src, executable("zstd")) as outer:
        for member in outer:
            if ms.safe_member(member.name) != archive["member"]:
                continue
            with outer.extractfile(member) as stream, tarfile.open(fileobj=stream, mode="r|*") as nested:
                for item in nested:
                    name = str(PurePosixPath(item.name))
                    if name not in wanted:
                        continue
                    if not item.isfile() or name in contents or item.size > ms.MAX_METADATA:
                        raise ms.SourceError(f"invalid notice member: {name}")
                    contents[name] = nested.extractfile(item).read()
                # Consume the exact bytes that were verified, including tar padding.
                while stream.read(1 << 16):
                    pass
    if contents.keys() != wanted.keys():
        raise ms.SourceError(f"missing notice members: {sorted(wanted.keys() - contents.keys())}")
    return [(dest, f"{archive['member']}!/{name}", contents[name]) for name, dest in wanted.items()]


def publish(target, previous, receipt, texts):
    """Only whitespace, wrapping and line endings may change without review."""
    files = []
    for name, origin, data in texts:
        old = (previous / name).read_bytes()
        if not old.strip() or old.split() != data.split():
            raise ms.SourceError(f"license text changed, review required: {name}")
        files.append(dict(file=name, sha256=hashlib.sha256(data).hexdigest(), source_member=origin))
    receipt["files"] = files
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
        stage = Path(tmp) / "notice"
        for name, _, data in texts:
            path = stage / name
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("xb") as out:
                out.write(data)
        (stage / RECEIPT).write_text(json.dumps(receipt, indent=2, ensure_ascii=False) + "\n",
                                     encoding="utf-8", newline="\n")
        if target.exists():
            raise FileExistsError(target)
        stage.rename(target)


def prepare(checkout, work, short, base, version, *, output=None):
    package = ms.PREFIX + ms.safe_name(short)
    ms.safe_name(base)
    plain = ms.archive_version(version)
    relative = Path("LICENSES/upstream") / short
    previous, receipt = latest(checkout / relative, package)
    if receipt.get("base", base) != base:
        raise ms.SourceError("unexpected source package")
    token = quote(version, safe="")
    if previous.parent.name == "versions" or previous == checkout / relative:
        relative /= Path("versions") / token
    else:
        relative /= version.replace(":", "~")
    target = (output or checkout) / relative
    if target.exists():
        raise FileExistsError(target)
    src, src_key = source_archive(base, version, work)
    binary, bin_key = signed(f"{REPO}/ucrt64/{package}-{plain}-any.pkg.tar.zst", src.parent)
    zstd = executable("zstd")
    _, metadata = ms.scan_archive(binary, zstd=zstd)
    _, expected, _, _ = ms.binary_metadata(metadata, dict(package=package, version=version, base=base))
    records, texts = ms.scan_archive(src, source=True, zstd=zstd)
    raw = texts[f"{base}/PKGBUILD"]
    if hashlib.sha256(raw).hexdigest() != expected:
        raise ms.SourceError("PKGBUILD checksum differs from signed binary")
    recipe = raw.decode("utf-8")
    info = ms.fields(texts[f"{base}/.SRCINFO"].decode("utf-8"))
    if f"{ms.single(info, 'pkgver')}-{ms.single(info, 'pkgrel')}" != plain:
        raise ms.SourceError("wrong source version")
    if package not in info.get("pkgname", []):
        raise ms.SourceError("source does not build the requested package")
    if licenses(recipe) != approved_licenses(receipt, base, work):
        raise ms.SourceError(f"SPDX license changed since {receipt['version']}, review required: {package}")
    inputs = payloads(recipe, info, base, records)
    candidates = [i for i in inputs if i["status"] == "verified" and i["member"].endswith(
        (".tar.xz", ".tar.gz", ".tar.bz2", ".tgz"))]
    if len(candidates) != 1:
        raise ms.SourceError("expected one verified upstream archive")
    notices = read_notices(src, candidates[0], receipt, version)
    evidence = dict(schema_version=1, package=package, version=version, base=base,
                    source_url=f"{REPO}/sources/{src.name}", source_archive_sha256=ms.sha256(src),
                    source_signature_fingerprint=src_key, recipe_sha256=expected,
                    binary_url=f"{REPO}/ucrt64/{binary.name}", binary_archive_sha256=ms.sha256(binary),
                    binary_signature_fingerprint=bin_key, payloads=inputs)
    publish(target, previous, evidence, notices)
    print(f"Verified {package} {version} against {receipt['version']}: {target}")
    return target


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("checkout", type=Path)
    parser.add_argument("work", type=Path)
    parser.add_argument("specs", nargs="+", metavar="SHORT:BASE:VERSION")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    for spec in args.specs:
        prepare(args.checkout, args.work, *spec.split(":", 2), output=args.output)


if __name__ == "__main__":
    main()
