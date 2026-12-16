# SPDX-License-Identifier: GPL-3.0-or-later
"""Where a produced file goes, and how it gets there.

Two rules hold for every file an app writes for the user. It never takes
the place of a file that is already there: a name that is taken becomes
`name_R01.ext`, `name_R02.ext`... (the usual convention of revisions). And
it appears whole or not at all: the text goes to a temporary file in the
same folder (so that the rename never crosses a disk), is flushed to the
disk, and only then takes its name, so a crash or a full disk leaves at
most a stray temporary file, never half a document under the real name.

A file of the app's own, updated in place, is replace() here or atomic.py.
"""

from __future__ import annotations

import os
import re
import tempfile
from contextlib import contextmanager
from pathlib import Path

from .atomic import replace_patiently, staged_bytes

MAX_REVISIONS = 9999        # past this a folder is not a folder of revisions any more: something is wrong
TEMPORARY_PREFIX = ".new-"  # a file being written, hidden on Linux, until it takes its name
REVISION_SUFFIX = re.compile(r"(?P<stem>.*?)_R(?P<number>[0-9]{2,})")


def _dotted(ext: str) -> str:
    return ext if not ext or ext.startswith(".") else "." + ext


def free_name(folder: str | os.PathLike, stem: str, ext: str, *, first_revision: int = 0) -> Path:
    """The first of `stem.ext`, `stem_R01.ext`, `stem_R02.ext`... that is not
    in `folder`. `ext` may come with or without its dot. The answer is true
    when it is given: the writers below still take care that a file made in
    the meantime by someone else is not overwritten."""
    folder, ext = Path(folder), _dotted(ext)
    for number in range(first_revision, MAX_REVISIONS + 1):
        name = stem if number == 0 else f"{stem}_R{number:02d}"
        candidate = folder / f"{name}{ext}"
        if not os.path.lexists(candidate):
            return candidate
    raise FileExistsError(f"{folder / (stem + ext)}: no available revision up to R{MAX_REVISIONS}")


def _temporary(folder: Path, text: str) -> str:
    """The text in a new temporary file in `folder`, on the disk: its path."""
    fd, tmp = tempfile.mkstemp(prefix=TEMPORARY_PREFIX, suffix=".tmp", dir=folder)
    try:
        # newline="": the text is written as it is, "\n" on Windows too, so
        # that the same text is the same bytes on both systems
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
    except BaseException:
        _discard(tmp)
        raise
    return tmp


def _discard(tmp: str) -> None:
    try:
        os.unlink(tmp)
    except FileNotFoundError:
        pass


def free_stem(folder: str | os.PathLike, stem: str, exts) -> str:
    """The first of `stem`, `stem_R01`, `stem_R02`... under which none of
    the extensions `exts` is taken in `folder`: the files of one
    piece of work (a text, its subtitles, its notes) then share their name,
    as a set, instead of one being `_R01` and its neighbour not."""
    folder = Path(folder)
    for n in range(MAX_REVISIONS + 1):
        candidate = stem if n == 0 else f"{stem}_R{n:02d}"
        if not any(os.path.lexists(folder / f"{candidate}{_dotted(ext)}") for ext in exts):
            return candidate
    raise FileExistsError(f"{folder / stem}: {MAX_REVISIONS} revisions already there")


def claim(
    tmp: str | os.PathLike, folder: str | os.PathLike, stem: str, ext: str, *, first_revision: int = 0,
) -> Path:
    """A finished temporary file of `folder` under the first free name (see
    free_name); the path it got. It takes its name with move_new, which
    fails rather than replace a file that appeared between the choice of
    the name and the write: then the next free name is taken. The temporary
    file is gone afterwards, also when this fails."""
    folder, tmp = Path(folder), os.fspath(tmp)
    try:
        while True:
            target = free_name(folder, stem, ext, first_revision=first_revision)
            try:
                move_new(tmp, target)
            except FileExistsError:
                continue
            return target
    except BaseException:
        _discard(tmp)
        raise


def write_revision(path: Path, data: bytes) -> Path:
    """Publish bytes as the next numbered revision without replacing any file."""
    path = Path(path)
    match = REVISION_SUFFIX.fullmatch(path.stem)
    stem, number = (match["stem"], int(match["number"])) if match else (path.stem, 0)
    with staged_bytes(path, data) as tmp:
        return claim(tmp, path.parent, stem, path.suffix, first_revision=number + 1)


def temporary_name(folder: str | os.PathLike, suffix: str) -> Path:
    """A new empty file in `folder` for a program to write into (an
    encoder's video), to be given its name with claim() when it is whole."""
    fd, tmp = tempfile.mkstemp(prefix=TEMPORARY_PREFIX, suffix=suffix, dir=folder)
    os.close(fd)
    return Path(tmp)


def write_new(folder: str | os.PathLike, stem: str, ext: str, text: str) -> Path:
    """`text` in a new file in `folder` under the first free name (see
    free_name and claim), atomically; the path it got."""
    folder = Path(folder)
    return claim(_temporary(folder, text), folder, stem, ext)


@contextmanager
def publish_new(path: Path, data: bytes | None = None):
    """Stage bytes or stream text next to the target, then claim the exact name."""
    if data is not None:
        with staged_bytes(path, data) as tmp:
            yield None
            move_new(tmp, path)
        return
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8-sig", newline="", dir=path.parent,
                                     prefix=TEMPORARY_PREFIX, delete=False) as out:
        try:
            yield out
            out.flush()
            os.fsync(out.fileno())
            out.close()
            move_new(out.name, path)
        finally:
            out.close()
            _discard(out.name)


def move_new(source: str | os.PathLike, dest: str | os.PathLike) -> None:
    """`source` to `dest` on the same disk, never over a file that is there
    (FileExistsError, and `source` stays where it is): the one way a file
    takes its name here. A hard link, which fails on a taken name, and the
    old name removed. Where the disk refuses hard links (FAT and exFAT,
    some network shares, the documents portal of a Flatpak: EPERM, EXDEV,
    ENOTSUP...) a rename that cannot replace either. On Windows the rename
    refuses a taken name by itself. Elsewhere it would replace, so the name
    is first made ours with an exclusive creation, which fails on a taken
    name as the link does, and the rename goes over that empty file of
    ours: the name holds nothing for an instant, never half a document
    (the writers here flush `source` to the disk before). OSError when it
    cannot be moved (a file open in another program on Windows): then it is
    where it was."""
    source, dest = os.fspath(source), os.fspath(dest)
    try:
        os.link(source, dest)
    except FileExistsError:
        raise
    except OSError:
        if os.name == "nt":
            os.rename(source, dest)
            return
        os.close(os.open(dest, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))
        try:
            os.replace(source, dest)
        except BaseException:
            _discard(dest)
            raise
        return
    try:
        os.unlink(source)
    except OSError:
        _discard(dest)
        raise


def to_revisions(folder: str | os.PathLike, stem: str, suffixes, exts, into: str) -> list[Path]:
    """The files of one set in `folder` (`stem` + a suffix + an extension:
    "x.md", "x_nomi.md"...) moved into its subfolder `into`, all under the
    same revision, `stem_R01` + suffix + extension, `stem_R02`... the first
    under which none of them is there: nothing is deleted, nothing replaced.
    Their new paths; [] when none is there. OSError when one cannot be
    moved: those moved before are put back, and the set stays whole."""
    folder = Path(folder)
    found = [(suffix, ext) for suffix in suffixes for ext in exts
             if os.path.isfile(folder / f"{stem}{suffix}{_dotted(ext)}")]
    if not found:
        return []
    revisions = folder / into
    revisions.mkdir(exist_ok=True)
    for n in range(1, MAX_REVISIONS + 1):
        names = [f"{stem}_R{n:02d}{suffix}{_dotted(ext)}" for suffix, ext in found]
        if not any(os.path.lexists(revisions / name) for name in names):
            break
    else:
        raise FileExistsError(f"{revisions / stem}: {MAX_REVISIONS} revisions already there")
    moved: list[tuple[Path, Path]] = []
    try:
        for (suffix, ext), name in zip(found, names, strict=True):
            source = folder / f"{stem}{suffix}{_dotted(ext)}"
            move_new(source, revisions / name)
            moved.append((source, revisions / name))
    except OSError:
        for source, dest in reversed(moved):
            try:
                move_new(dest, source)
            except OSError:
                pass            # it stays in the revisions, under its new name: nothing is lost
        raise
    return [dest for _source, dest in moved]


def replace(path: str | os.PathLike, text: str) -> None:
    """`text` as the new content of `path`, atomically: for a file of the
    app's own that is updated in place (a session), never for one of the
    user's outputs (write_new)."""
    path = Path(path)
    tmp = _temporary(path.parent, text)
    try:
        replace_patiently(tmp, path)
    except BaseException:
        _discard(tmp)
        raise

