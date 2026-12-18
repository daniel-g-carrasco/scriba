#!/usr/bin/env python3
"""Freeze corresponding MSYS2 sources without executing package recipes.

Reads a bundle's PACKAGES.json, verifies signed binary/source packages, ties
PKGBUILD to binary BUILDINFO, checks declared source hashes and records VCS/SKIP
inputs explicitly. Archives are streamed, never extracted into the filesystem.
Output must be outside this checkout. The result is build evidence, not a claim
of legal compliance or a byte-identical rebuild.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import urllib.error
import urllib.parse
from pathlib import Path

try:
    import gstplay_receipt
    import msys2_sources as ms
except ModuleNotFoundError:
    from tools import gstplay_receipt, msys2_sources as ms

ROOT = Path(__file__).resolve().parent.parent
PREFIX = ms.PREFIX
SourceError = ms.SourceError
archive_reader = ms.archive_reader
signature_fingerprint = ms.signature_fingerprint
safe_member = ms.safe_member
safe_name = ms.safe_name
sha256 = ms.sha256

# MSYS2 packages whose signed source archive holds a PKGBUILD other than the
# one their binary was built from (the binary's BUILDINFO names its recipe by
# SHA-256). Each is pinned to one exact version and to both hashes; the
# binary's recipe is kept in build-aux/windows/recipes with the upstream
# commit it comes from, checked against BUILDINFO and written next to the
# signed source archive, which is still collected and verified in full.
RECIPE_EXCEPTIONS = {
    ("mingw-w64-ngtcp2", "1.26.0-3"): {
        "source_recipe_sha256": "60a51a9798101918d53da520eedad57d8fb3806db8f0e4590d89459904c2cfea",
        "binary_recipe_sha256": "e0b9dd96ad451722cab78354a35eeadcf83c7a7aaed1adb658ec89689fe0ac1d",
        "recipe": "build-aux/windows/recipes/mingw-w64-ngtcp2-1.26.0-3.PKGBUILD",
        "recipe_url": "https://raw.githubusercontent.com/msys2/MINGW-packages/"
                      "f6fe8c6a81c3f6e51c900d9b0ceb4bf87f615b17/mingw-w64-ngtcp2/PKGBUILD",
        "reason": "MSYS2 made the 1.26.0-3 source archive from MINGW-packages d31c8313 (OpenSSL 4.1.0, "
                  "pkgrel 3) and built the binary from f6fe8c6a, which only adds openssl-3 to makedepends "
                  "without a new pkgrel; the two recipes differ in that one line (verified 16/11/2026).",
    },
}


def recipe_exception(base, version, source_hash, binary_hash, root=None):
    """The verified exception for this exact package, or None: both hashes
    must be the recorded ones and the kept recipe must hash as BUILDINFO."""
    known = RECIPE_EXCEPTIONS.get((base, version))
    if known is None or (source_hash, binary_hash) != (known["source_recipe_sha256"], known["binary_recipe_sha256"]):
        return None
    recipe = (root or ROOT) / known["recipe"]
    if not recipe.is_file() or sha256(recipe) != binary_hash:
        raise SourceError("kept binary recipe is missing or differs from BUILDINFO")
    return {**known, "path": recipe}


def evidence_token(package, version):
    return urllib.parse.quote(safe_name(package) + "-" + ms.safe_version(version), safe="+_.~-@")


def package_repositories(package):
    if package.startswith(PREFIX):
        return "https://repo.msys2.org/mingw/ucrt64", "https://repo.msys2.org/mingw/sources", "any"
    if package.startswith("mingw-"):
        raise SourceError("unsupported MinGW environment: expected UCRT64")
    return "https://repo.msys2.org/msys/x86_64", "https://repo.msys2.org/msys/sources", "x86_64"


def require_external_output(path):
    path = Path(path).resolve()
    if path == ROOT or ROOT in path.parents:
        raise SourceError("output must be outside the source repository")
    return path


def bundle_path(bundle, relative):
    relative = safe_member(relative)
    root = Path(bundle).resolve()
    path = (root / relative).resolve()
    if root not in path.parents or not path.is_file():
        raise SourceError(f"bundle file missing or outside bundle: {relative}")
    return path


def load_inventory(path):
    path = Path(path)
    if path.suffix.lower() == ".json":
        data = json.loads(path.read_text(encoding="utf-8"))
        if data.get("schema_version") != 1 or not isinstance(data.get("packages"), list):
            raise SourceError("unsupported inventory schema")
        kind = "json"
    else:
        rows = []
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.startswith("| "):
                cells = [cell.strip() for cell in line.split("|")[1:-1]]
                if len(cells) >= 2 and cells[0] not in ("Package", "---"):
                    rows.append({"package": PREFIX + cells[0], "version": cells[1], "files": []})
        data, kind = {"schema_version": 1, "packages": rows}, "markdown-incomplete"
    if not data["packages"]:
        raise SourceError("inventory contains no packages")
    seen = set()
    for entry in data["packages"]:
        name = safe_name(entry["package"])
        ms.safe_version(entry["version"])
        if name in seen:
            raise SourceError(f"duplicate inventory package: {name}")
        seen.add(name)
        for file in entry.get("files", []):
            safe_member(file)
        for file, origin in entry.get("origins", {}).items():
            safe_member(file)
            safe_member(origin["package_file"])
        for origin in entry.get("module_origins", {}).values():
            safe_member(origin["package_file"])
    for generated in data.get("generated_files", []):
        safe_member(generated["file"])
        for origin in generated.get("project_inputs", []):
            safe_member(origin["project_file"])
        for origin in generated.get("inputs", []):
            safe_name(origin["package"])
            safe_member(origin["package_file"])
    custom = data.get("custom_components", [])
    if len(custom) > 1 or any(item.get("component") != "gstplay" for item in custom):
        raise SourceError("unsupported custom component inventory")
    package_files = {file for entry in data["packages"]
                     for file in [*entry.get("files", []), *entry.get("origins", {})]}
    for component in custom:
        if component.get("files") != ["_internal/libgstplay-1.0-0.dll"]:
            raise SourceError("unexpected custom GstPlay file mapping")
        if package_files.intersection(component["files"]):
            raise SourceError("custom GstPlay cannot claim a pacman file origin")
    data["inventory_kind"] = kind
    return data


def inspect_source(path, base, recipe_hash, zstd=None, version=None):
    safe_name(base)
    records, texts = ms.scan_archive(path, source=True, zstd=zstd)
    recipe = texts.get(f"{base}/PKGBUILD")
    srcinfo = texts.get(f"{base}/.SRCINFO")
    if recipe is None or srcinfo is None:
        raise SourceError("source archive is missing PKGBUILD or SRCINFO")
    actual = hashlib.sha256(recipe).hexdigest()
    exception = None
    if actual != recipe_hash:
        exception = recipe_exception(base, version, actual, recipe_hash)
        if exception is None:
            raise SourceError("PKGBUILD checksum differs from binary BUILDINFO")
    info = ms.fields(srcinfo.decode("utf-8"))
    if ms.single(info, "pkgbase") != base:
        raise SourceError("source pkgbase differs from binary")
    payloads = ms.source_payloads(base, info, records)
    result = {"base": base, "recipe_sha256": actual, "payloads": payloads,
              "unhashed_sources": sum(payload["status"] != "verified" for payload in payloads)}
    if exception is not None:
        result["recipe_exception"] = {"binary_recipe_sha256": recipe_hash, "recipe_url": exception["recipe_url"],
                                      "reason": exception["reason"], "path": exception["path"]}
    return result


def inspect_binary(path, entry, bundle, zstd=None):
    origins = entry.get("origins", {})
    module_origins = entry.get("module_origins", {})
    generated_inputs = entry.get("_generated_inputs", [])
    wanted = {safe_member(value["package_file"])
              for value in [*origins.values(), *module_origins.values(), *generated_inputs]}
    records, texts = ms.scan_archive(path, wanted=wanted, zstd=zstd)
    base, recipe_hash, pkg, build = ms.binary_metadata(texts, entry)
    files = []
    for relative in entry.get("files", []):
        actual = sha256(bundle_path(bundle, relative))
        origin = origins.get(relative)
        if origin is None:
            raise SourceError(f"bundle file has no package origin: {relative}")
        source = records.get(safe_member(origin["package_file"]), {})
        if actual != origin["sha256"] or actual != source.get("hashes", {}).get("sha256"):
            raise SourceError(f"bundle file checksum differs from binary package: {relative}")
        files.append({"file": relative, "package_file": origin["package_file"], "sha256": actual, "status": "verified"})
    modules = []
    for module, origin in module_origins.items():
        source = records.get(safe_member(origin["package_file"]), {})
        if origin["sha256"] != source.get("hashes", {}).get("sha256"):
            raise SourceError(f"module input checksum differs from binary package: {module}")
        modules.append({"module": module, **origin, "status": "input_verified"})
    generated = []
    for origin in generated_inputs:
        source = records.get(safe_member(origin["package_file"]), {})
        if origin["sha256"] != source.get("hashes", {}).get("sha256"):
            raise SourceError("generated file input checksum differs from binary package")
        generated.append({**origin, "status": "input_verified"})
    return {"base": base, "recipe_sha256": recipe_hash, "files": files, "module_inputs": modules,
            "generated_inputs": generated,
            "pkginfo_text": pkg.decode("utf-8"), "buildinfo_text": build.decode("utf-8")}


def write_new(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        if path.read_bytes() != data:
            raise SourceError(f"existing evidence differs: {path.name}")
        return
    with path.open("xb") as stream:
        stream.write(data)


def copy_new(source, destination):
    source, destination = Path(source), Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.exists():
        if sha256(source) != sha256(destination):
            raise SourceError(f"existing evidence differs: {destination.name}")
        return
    with source.open("rb") as incoming, destination.open("xb") as outgoing:
        shutil.copyfileobj(incoming, outgoing, 1 << 20)


def public_keyring(data):
    if b"PRIVATE KEY" in data:
        raise SourceError("a public keyring is required")
    if b"-----BEGIN PGP PUBLIC KEY BLOCK-----" not in data:
        return data
    packets = []
    for block in re.findall(rb"-----BEGIN PGP PUBLIC KEY BLOCK-----(.*?)-----END PGP PUBLIC KEY BLOCK-----", data, re.DOTALL):
        body = []
        for line in block.splitlines():
            line = line.strip()
            if line and b":" not in line and not line.startswith(b"="):
                body.append(line)
        packets.append(base64.b64decode(b"".join(body), validate=True))
    if not packets:
        raise SourceError("empty public keyring")
    return b"".join(packets)


def verify_signature(archive, signature, work, gpgv):
    done = subprocess.run([str(gpgv), "--homedir", ".", "--keyring", "./msys2-public.gpg", "--status-fd", "1",
                           str(Path(signature).resolve()), str(Path(archive).resolve())], cwd=work,
                          capture_output=True, check=False, text=True, errors="replace")
    fingerprint = signature_fingerprint(done.stdout, done.returncode)
    return {"fingerprint": fingerprint, "archive_sha256": sha256(archive), "signature_sha256": sha256(signature)}


def exact_archive(stem, suffix, repository, folder, caches=()):
    safe_name(stem)
    for extension in ("zst", "xz", "gz"):
        filename = f"{stem}.{suffix}.tar.{extension}"
        for cache in (folder, *caches):
            path = Path(cache) / filename
            if path.is_file() and path.with_name(filename + ".sig").is_file():
                if path.parent != folder:
                    copy_new(path, Path(folder) / filename)
                    write_new(Path(folder) / (filename + ".sig"), path.with_name(filename + ".sig").read_bytes())
                return Path(folder) / filename, repository.rstrip("/") + "/" + urllib.parse.quote(filename)
    for extension in ("zst", "xz", "gz"):
        filename = f"{stem}.{suffix}.tar.{extension}"
        url = repository.rstrip("/") + "/" + urllib.parse.quote(filename)
        try:
            archive = ms.download(url, Path(folder) / filename)
            ms.download(url + ".sig", Path(folder) / (filename + ".sig"))
            return archive, url
        except urllib.error.HTTPError as error:
            if error.code != 404:
                raise
    raise SourceError(f"exact archive unavailable: {stem}.{suffix}.tar.*")


def installed_version(pacman_root, package):
    local = Path(pacman_root) / "var/lib/pacman/local"
    for path in local.glob(package + "-*/desc"):
        data = path.read_text(encoding="utf-8")
        name = re.search(r"%NAME%\n([^\n]+)", data)
        version = re.search(r"%VERSION%\n([^\n]+)", data)
        if name and name.group(1) == package and version:
            return version.group(1)
    raise SourceError(f"installed build package not found: {package}")


def own_ffmpeg(args, output, bundle):
    if not all((args.ffmpeg_build, args.ffmpeg_source, args.ffmpeg_script)):
        raise SourceError("own FFmpeg needs BUILD.txt, source tarball and build script")
    text = args.ffmpeg_build.read_text(encoding="utf-8")
    expected = re.search(r"^SHA-256 of the sources: ([0-9a-f]{64})$", text, re.MULTILINE)
    url = re.search(r"^Sources: (https://\S+)$", text, re.MULTILINE)
    if not expected or not url or sha256(args.ffmpeg_source) != expected.group(1):
        raise SourceError("own FFmpeg source checksum differs from BUILD.txt")
    directory = output / "own-ffmpeg"
    for path in (args.ffmpeg_build, args.ffmpeg_source, args.ffmpeg_script):
        copy_new(path, directory / path.name)
    binaries = []
    for name in ("ffmpeg.exe", "ffprobe.exe"):
        built = args.ffmpeg_build.parent / "bin" / name
        shipped = bundle / "_internal" / name
        if not built.is_file() or not shipped.is_file() or sha256(built) != sha256(shipped):
            raise SourceError(f"own FFmpeg program differs from build: {name}")
        binaries.append({"file": "_internal/" + name, "sha256": sha256(shipped)})
    return {"kind": "own_ffmpeg", "url": url.group(1), "source_sha256": expected.group(1),
            "inputs": [{"file": "own-ffmpeg/" + p.name, "sha256": sha256(p)}
                       for p in (args.ffmpeg_build, args.ffmpeg_source, args.ffmpeg_script)], "programs": binaries}


def own_gstplay(receipt_path, output, bundle, component, *, project_root=ROOT):
    receipt_path = Path(receipt_path)
    receipt = gstplay_receipt.read_receipt(receipt_path, project_root=project_root)
    if (receipt != component["receipt"] or component["files"] != ["_internal/libgstplay-1.0-0.dll"]
            or receipt["outputs"][0]["file"] != "bin/libgstplay-1.0-0.dll"):
        raise SourceError("GstPlay receipt differs from the bundle inventory")
    program = {"file": component["files"][0], "sha256": receipt["outputs"][0]["sha256"]}
    if sha256(bundle_path(bundle, program["file"])) != program["sha256"]:
        raise SourceError("GstPlay library differs from the bundle source pair")
    notices = Path(bundle) / "_internal/licenses/gstplay"
    if sha256(notices / "BUILD.json") != sha256(receipt_path):
        raise SourceError("GstPlay bundle receipt differs from the build")
    inputs = [receipt_path, receipt_path.parent / receipt["source"]["file"],
              receipt_path.parent / receipt["patch"]["file"],
              *[receipt_path.parent / item["file"] for item in receipt["licence_files"]],
              gstplay_receipt.relative_file(project_root, receipt["recipe"]["project_file"]),
              gstplay_receipt.relative_file(project_root, "tools/gstplay_receipt.py")]
    for item in [receipt["patch"], *receipt["licence_files"]]:
        if sha256(notices / item["file"]) != sha256(receipt_path.parent / item["file"]):
            raise SourceError("GstPlay bundle notice differs from the source pair")
    directory = Path(output) / "own-gstplay"
    for path in inputs:
        copy_new(path, directory / path.name)
    return {"kind": "own_gstplay", "receipt": receipt,
            "inputs": [{"file": "own-gstplay/" + path.name, "sha256": sha256(path)} for path in inputs],
            "programs": [program]}


def collect(args):
    output = require_external_output(args.output)
    if (output / "manifest.json").exists():
        raise SourceError("final manifest exists; choose a new output revision")
    inventory = load_inventory(args.inventory)
    entries = [dict(entry) for entry in inventory["packages"]]
    if (args.bundle / "_internal/licenses/gstplay/BUILD.json").is_file() != bool(inventory.get("custom_components")):
        raise SourceError("GstPlay custom inventory and bundle receipt differ")
    for generated in inventory.get("generated_files", []):
        if sha256(bundle_path(args.bundle, generated["file"])) != generated["sha256"]:
            raise SourceError("generated bundle file checksum differs from inventory")
        for origin in generated.get("project_inputs", []):
            if sha256(bundle_path(ROOT, origin["project_file"])) != origin["sha256"]:
                raise SourceError("project input checksum differs from inventory")
        for origin in generated.get("inputs", []):
            entry = next((item for item in entries if item["package"] == origin["package"]), None)
            if entry is None:
                raise SourceError("generated file input package is absent from inventory")
            entry.setdefault("_generated_inputs", []).append(origin)
    if args.include_pyinstaller and not any(e["package"] == PREFIX + "pyinstaller" for e in entries):
        entries.append({"package": PREFIX + "pyinstaller", "version": installed_version(args.pacman_root, PREFIX + "pyinstaller"),
                        "files": [], "role": "bootloader-build-tool"})
    for package in args.extra_package:
        name, separator, version = package.partition("=")
        safe_name(name)
        version = version if separator else installed_version(args.pacman_root, name)
        if not any(entry["package"] == name for entry in entries):
            entries.append({"package": name, "version": ms.safe_version(version), "files": [], "role": "extra-build-tool"})
    if args.select:
        selected = set(args.select)
        entries = [entry for entry in entries if entry["package"] in selected or entry["package"].removeprefix(PREFIX) in selected]
        if not entries:
            raise SourceError("no selected package is in the inventory")
    output.mkdir(parents=True, exist_ok=True)
    work = output / "verification"
    work.mkdir(exist_ok=True)
    key_data = args.keyring.read_bytes()
    write_new(work / "msys2-public.gpg", public_keyring(key_data))
    write_new(output / "inventory.json", args.inventory.read_bytes())
    cache = require_external_output(args.cache or (output.parent / "binary-download-cache"))
    cache.mkdir(parents=True, exist_ok=True)
    manifest = {"schema_version": 1, "inventory_kind": inventory["inventory_kind"],
                "inventory_sha256": sha256(args.inventory), "subset": bool(args.select),
                "keyring_sha256": hashlib.sha256(key_data).hexdigest(),
                "verification_keyring_sha256": sha256(work / "msys2-public.gpg"),
                "generated_files": inventory.get("generated_files", []),
                "packages": [], "errors": [], "own_sources": []}
    for number, entry in enumerate(entries, 1):
        print(f"[{number}/{len(entries)}] {entry['package']} {entry['version']}", flush=True)
        try:
            binary_repo, source_repo, architecture = package_repositories(entry["package"])
            binary_repo, source_repo = args.binary_repo or binary_repo, args.source_repo or source_repo
            stem = safe_name(entry["package"] + "-" + ms.archive_version(entry["version"]) + "-" + architecture)
            # The installed package cache is read only. Downloads go to our separate cache.
            binary, binary_url = exact_archive(stem, "pkg", binary_repo, cache, (args.package_cache,))
            binary_signature = verify_signature(binary, binary.with_name(binary.name + ".sig"), work, args.gpgv)
            checked = inspect_binary(binary, entry, args.bundle, args.zstd)
            source_stem = safe_name(checked["base"] + "-" + ms.archive_version(entry["version"]))
            archive, source_url = exact_archive(source_stem, "src", source_repo, output / "archives", args.source_cache)
            signature = verify_signature(archive, archive.with_name(archive.name + ".sig"), work, args.gpgv)
            source = inspect_source(archive, checked["base"], checked["recipe_sha256"], args.zstd, entry["version"])
            if "recipe_exception" in source:          # the binary's own recipe, beside the source archive
                kept = source["recipe_exception"].pop("path")
                name = safe_name(checked["base"] + "-" + ms.archive_version(entry["version"])) + ".binary.PKGBUILD"
                write_new(output / "archives" / name, kept.read_bytes())
                source["recipe_exception"]["file"] = "archives/" + name
            token = evidence_token(entry["package"], entry["version"])
            for field, suffix in (("pkginfo_text", "PKGINFO"), ("buildinfo_text", "BUILDINFO")):
                write_new(output / "metadata" / (token + "." + suffix), checked.pop(field).encode("utf-8"))
            manifest["packages"].append({"package": entry["package"], "version": entry["version"],
                                         "binary_url": binary_url, "binary": binary_signature, **checked,
                                         "source_url": source_url, "archive": "archives/" + archive.name,
                                         "source_signature": signature, "signature": "archives/" + archive.name + ".sig",
                                         "archive_bytes": archive.stat().st_size, "source": source})
            matched = "binary recipe kept beside it" if "recipe_exception" in source else "recipe matched"
            print(f"  {archive.stat().st_size / 2**20:.1f} MiB; {matched}; {source['unhashed_sources']} unchecked inputs", flush=True)
        except (SourceError, OSError, ValueError, subprocess.SubprocessError) as error:
            detail = str(error) if isinstance(error, SourceError) else type(error).__name__
            manifest["errors"].append({"package": entry["package"], "version": entry["version"], "error": detail})
            print(f"  BLOCKED: {detail}", flush=True)
        # An append-only journal survives interruption without replacing prior evidence.
        with (output / "journal.jsonl").open("a", encoding="utf-8") as journal:
            journal.write(json.dumps({"package": entry["package"], "collected": len(manifest["packages"]),
                                      "blocked": len(manifest["errors"])}) + "\n")
    if (args.ffmpeg_build or args.ffmpeg_source or args.ffmpeg_script
            or (not args.select and (args.bundle / "_internal/licenses/ffmpeg/BUILD.txt").is_file())):
        try:
            manifest["own_sources"].append(own_ffmpeg(args, output, args.bundle))
        except SourceError as error:
            manifest["errors"].append({"package": "own-ffmpeg", "error": str(error)})
    for component in inventory.get("custom_components", []):
        try:
            path = getattr(args, "gstplay_build", None) or ROOT / "build/gstplay/BUILD.json"
            manifest["own_sources"].append(own_gstplay(path, output, args.bundle, component))
        except (SourceError, OSError, ValueError, KeyError, tarfile.TarError) as error:
            manifest["errors"].append({"package": "own-gstplay",
                                       "error": str(error) if isinstance(error, ValueError) else type(error).__name__})
    manifest["collection_complete"] = not manifest["errors"] and not args.select and inventory["inventory_kind"] == "json"
    manifest["unhashed_sources"] = sum(p["source"]["unhashed_sources"] for p in manifest["packages"])
    manifest["manual_review_required"] = bool(manifest["unhashed_sources"])
    write_new(output / "manifest.json", (json.dumps(manifest, indent=2) + "\n").encode("utf-8"))
    print(f"Collected {len(manifest['packages'])}; blocked {len(manifest['errors'])}; unchecked inputs {manifest['unhashed_sources']}")
    return 1 if manifest["errors"] else 0


def parser():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--inventory", type=Path, required=True)
    p.add_argument("--bundle", type=Path, required=True, help="bundle root, containing _internal")
    p.add_argument("--output", type=Path, required=True)
    p.add_argument("--pacman-root", type=Path, default=Path("C:/msys64") if os.name == "nt" else Path("/"))
    p.add_argument("--package-cache", type=Path)
    p.add_argument("--cache", type=Path)
    p.add_argument("--source-cache", type=Path, action="append", default=[])
    p.add_argument("--binary-repo", help="override the official package repository")
    p.add_argument("--source-repo", help="override the official source repository")
    p.add_argument("--keyring", type=Path)
    p.add_argument("--gpgv", default=shutil.which("gpgv"))
    p.add_argument("--zstd", default=shutil.which("zstd"))
    p.add_argument("--select", action="append", default=[])
    p.add_argument("--extra-package", action="append", default=[])
    p.add_argument("--include-pyinstaller", action=argparse.BooleanOptionalAction, default=True)
    p.add_argument("--gstplay-build", type=Path, help="custom GstPlay BUILD.json; defaults to build/gstplay/BUILD.json")
    p.add_argument("--ffmpeg-build", type=Path)
    p.add_argument("--ffmpeg-source", type=Path)
    p.add_argument("--ffmpeg-script", type=Path)
    return p


def main(argv=None):
    args = parser().parse_args(argv)
    args.package_cache = args.package_cache or args.pacman_root / "var/cache/pacman/pkg"
    args.keyring = args.keyring or args.pacman_root / "usr/share/pacman/keyrings/msys2.gpg"
    try:
        if not args.gpgv:
            raise SourceError("gpgv is required")
        return collect(args)
    except (SourceError, OSError, ValueError) as error:
        print(f"Source collection failed: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
