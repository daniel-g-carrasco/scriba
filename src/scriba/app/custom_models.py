"""Whisper models of the user's own, used in place of the catalogue's.

Two ways to have one. A ggml file already on the computer stays where it
is: Scriba reads it and never moves nor deletes it. A file published on
Hugging Face is named by the user ("owner/repository/file.bin", or the
file's address): the repository's API gives its commit, its size and its
SHA-256, and the download is the catalogue's own (models.download): fixed
to that commit, on Hugging Face's hosts only, resumed, checked against the
hash before it takes its name. Before it, the first 64 KB are read with a
Range request, so that a checkpoint still to be converted or a GGUF file is
refused without fetching a gigabyte.

The conversion from the Transformers or PyTorch formats is not done here:
it needs PyTorch and the model's source repository (whisper.cpp's
models/convert-h5-to-ggml.py), and the instructions are in docs/cli.md.

Every model is checked again before each use (core/ggml.py walks the
whole file as whisper.cpp reads it, in milliseconds), with the language
asked. A model that cannot be used never stops the work: jobs.py falls
back on Fast and says why.

The settings keep each as a table in Config.custom_models: its id
("custom-" and the first 12 hex digits of its SHA-256; the speeds measured
are kept under it, so that a model never takes another's), the name shown,
the file, its size and hash, the address it came from and its licence.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import re
import threading
from dataclasses import asdict, dataclass, fields
from pathlib import Path
from urllib.parse import quote, urlsplit

from scriba import EXE_NAME, __version__
from scriba.core import ggml
from scriba.i18n import _

from . import models
from .task import Failure, check

PREFIX = "custom-"
PEEK = 1 << 16                  # bytes read before a download: the header and the mel filters
API_LIMIT = 8 << 20             # the most a repository's description may weigh
SITE = "https://huggingface.co"
_PART = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")


class Unusable(Failure):
    """The model cannot be used: a sentence to show, and the detail for the log."""


@dataclass(frozen=True)
class Custom:
    id: str                     # PREFIX + the first 12 hex digits of sha256
    name: str                   # as the user sees it
    path: str                   # the file
    sha256: str
    size: int
    url: str = ""               # the file on Hugging Face at a fixed commit; "": a file of the user's
    licence: str = ""           # as the repository declares it

    def to_json(self) -> dict:
        return asdict(self)

    @classmethod
    def from_json(cls, data) -> Custom:
        """ValueError when `data` is not a custom model as the settings keep it."""
        if data.__class__ is not dict:
            raise ValueError("a custom model is a table")
        kinds = {f.name: (int if f.name == "size" else str) for f in fields(cls)}
        if not {"id", "name", "path", "sha256", "size"} <= data.keys() <= kinds.keys():
            raise ValueError(f"custom model fields {sorted(data)}")
        if any(data[k].__class__ is not kinds[k] for k in data):
            raise ValueError("a custom model field of another type")
        custom = cls(**data)
        if (not re.fullmatch(r"[0-9a-f]{64}", custom.sha256) or custom.id != identifier(custom.sha256)
                or custom.size <= 0 or not custom.name.strip() or not custom.path):
            raise ValueError(f"custom model {custom.id!r}")
        return custom

    @property
    def downloaded(self) -> bool:
        """Scriba downloaded it into its own folder (and may delete it)."""
        return bool(self.url)

    @property
    def repository(self) -> str:
        parts = urlsplit(self.url).path.strip("/").split("/")
        return "/".join(parts[:2]) if self.url else ""

    def as_model(self) -> models.Model:
        """The catalogue's description of it, for the download and its queue."""
        return models.Model(self.id, Path(self.path).name, self.url, self.sha256, self.size, self.licence,
                            self.repository, f"{SITE}/{self.repository}" if self.url else "", models.HUGGING_FACE)


def check_table(value) -> None:
    """Config's check of custom_models: a list of custom models, each once."""
    if value.__class__ is not list:
        raise ValueError("is not a list")
    ids = [Custom.from_json(item).id for item in value]
    if len(ids) != len(set(ids)):
        raise ValueError("a custom model is there twice")


def identifier(sha256: str) -> str:
    return PREFIX + sha256[:12]


def entries(items) -> list[Custom]:
    return [Custom.from_json(item) for item in items]


def find(items, key: str) -> Custom | None:
    return next((custom for custom in entries(items) if custom.id == key), None)


def choices(items) -> list[tuple[str, str]]:
    """The whisper models to choose from: (the settings' value, the name
    shown), the catalogue's first."""
    return [("turbo", _("Fast")), ("large", _("Precise, slower")), *((c.id, c.name) for c in entries(items))]


def describe(header: ggml.Header, size: int) -> str:
    """What the model is, in a line: "small · 80 mel · multilingual · q5_0 ·
    about 0.6 GB of memory"."""
    shape = header.size or _("{layers} layers").format(layers=header.audio_layers)
    if header.lighter_decoder:
        shape = _("{size}, {layers}-layer decoder").format(size=shape, layers=header.text_layers)
    languages = _("multilingual") if header.multilingual else _("English only")
    memory = _("about {size} GB of memory").format(size=f"{header.memory(size) / 1e9:.1f}")
    return " · ".join((shape, f"{header.mels} mel", languages, header.weights, memory))


def _refusal(name: str, error: ggml.NotWhisper) -> Unusable:
    sentence = {
        "gguf": _("“{name}” is a GGUF file: whisper.cpp reads whisper models in its own ggml format (.bin)."),
        "checkpoint": _("“{name}” is a model still to be converted (PyTorch, Transformers or CTranslate2): "
                        "convert it to ggml first."),
        "truncated": _("“{name}” is cut short: download it or copy it again."),
    }.get(error.kind, _("“{name}” is not a whisper model whisper.cpp can read."))
    return Unusable(sentence.format(name=name), f"{error.kind}: {error}")


def inspect(path: str | os.PathLike, name: str = "") -> ggml.Header:
    """The model's header, the whole file walked. Unusable when it is not
    there or whisper.cpp would refuse it."""
    path = Path(path)
    name = name or path.name
    try:
        with open(path, "rb") as stream:
            return ggml.read(stream, os.fstat(stream.fileno()).st_size)
    except ggml.NotWhisper as e:
        raise _refusal(name, e) from None
    except OSError as e:
        raise Unusable(_("“{name}” cannot be read ({reason}).").format(name=name, reason=e.strerror or e),
                       str(e)) from None


def usable(custom: Custom, language: str, cancelled=None) -> ggml.Header:
    """The header of a model about to be used for `language`; Unusable,
    with the sentence to show, when it cannot be."""
    path = Path(custom.path)
    try:
        valid = models.verify(custom.as_model(), path.parent, cancelled=cancelled)
    except OSError as e:
        raise Unusable(_("“{name}” is not there any more ({path}).").format(name=custom.name, path=path),
                       str(e)) from None
    if not valid:
        if not path.is_file():
            raise Unusable(_("“{name}” is not there any more ({path}).").format(name=custom.name, path=path),
                           str(path))
        raise Unusable(_("“{name}” has changed since it was added: add it again.").format(name=custom.name),
                       "model checksum mismatch")
    header = inspect(path, custom.name)
    if not header.multilingual and language != "en":
        raise Unusable(_("“{name}” knows English only: choose English as the language, or another model.").format(
            name=custom.name), f"English-only model, language {language}")
    return header


def from_file(path: str | os.PathLike, cancelled: threading.Event | None = None) -> Custom:
    """A ggml file of the user's, checked and hashed (a gigabyte: a few
    seconds, in a thread). Unusable when it is not a model."""
    path = Path(path).resolve()
    inspect(path)
    digest = hashlib.sha256()
    size = 0
    with open(path, "rb") as stream:
        while chunk := stream.read(models.CHUNK):
            check(cancelled)
            digest.update(chunk)
            size += len(chunk)
    sha = digest.hexdigest()
    return Custom(identifier(sha), path.stem, str(path), sha, size)


def parse_reference(text: str) -> tuple[str, str, str]:
    """(repository, revision, file) of "owner/repository/file.bin", or of the
    file's address on Hugging Face (…/resolve/<revision>/… or …/blob/…).
    Unusable for anything else."""
    text = text.strip()
    parts = urlsplit(text)
    if parts.scheme or text.startswith("huggingface.co/"):
        if not parts.scheme:
            parts = urlsplit("https://" + text)
        path = parts.path.strip("/").split("/")
        if (parts.scheme != "https" or (parts.hostname or "").lower() not in ("huggingface.co", "www.huggingface.co")
                or len(path) < 5 or path[2] not in ("resolve", "blob")):
            raise _not_a_reference(text)
        repository, revision, file = path[:2], path[3], path[4:]
    else:
        path = text.strip("/").split("/")
        if len(path) < 3:
            raise _not_a_reference(text)
        repository, revision, file = path[:2], "main", path[2:]
    if not all(_PART.fullmatch(p) for p in (*repository, revision, *file)):
        raise _not_a_reference(text)
    return "/".join(repository), revision, "/".join(file)


def _not_a_reference(text: str) -> Unusable:
    return Unusable(_("Give a file on Hugging Face as owner/repository/file.bin, or the file's address."), text)


def _get(url: str, opener, headers: dict | None = None, limit: int = API_LIMIT) -> bytes:
    import urllib.error
    import urllib.request
    request = urllib.request.Request(url, headers={"User-Agent": f"{EXE_NAME}/{__version__}", **(headers or {})})
    try:
        with opener.open(request, timeout=models.TIMEOUT) as response:
            return response.read(limit)
    except urllib.error.HTTPError as e:
        if e.code in (401, 403, 404):
            raise Unusable(_("Hugging Face has no public file there (it answered {code}).").format(code=e.code),
                           f"{e.code} {url}") from None
        raise Unusable(_("Hugging Face answered {code}: try again later.").format(code=e.code),
                       f"{e.code} {url}") from None
    except (urllib.error.URLError, OSError) as e:
        raise Unusable(_("Hugging Face could not be reached: check the connection and try again."),
                       f"{type(e).__name__}: {getattr(e, 'reason', e)}") from None


def resolve(text: str, folder: str | os.PathLike, cancelled: threading.Event | None = None,
            opener=None) -> Custom:
    """The file `text` names on Hugging Face, fixed to its commit and
    checked by its first bytes, as the custom model it will be once
    downloaded into `folder` (the models' folder). Unusable, with the
    sentence to show, when it is not a ggml whisper model or cannot be had."""
    repository, revision, file = parse_reference(text)
    guard = models.Model("", "", SITE, "", 0, "", "", "", models.HUGGING_FACE)
    opener = opener or models.guarded_opener(guard)
    data = _get(f"{SITE}/api/models/{repository}/revision/{quote(revision, safe='')}?blobs=true", opener)
    try:
        info = json.loads(data)
        commit = info["sha"]
        entry = next((s for s in info.get("siblings") or [] if s.get("rfilename") == file), None)
        licence = str((info.get("cardData") or {}).get("license") or "")
    except (ValueError, KeyError, TypeError, AttributeError) as e:
        raise Unusable(_("Hugging Face's description of {repository} cannot be read.").format(
            repository=repository), str(e)) from None
    if entry is None:
        raise Unusable(_("{repository} has no file {file}.").format(repository=repository, file=file),
                       f"{repository}@{commit}")
    lfs = entry.get("lfs") or {}
    sha, size = str(lfs.get("sha256") or ""), lfs.get("size") or entry.get("size")
    if not re.fullmatch(r"[0-9a-f]{64}", sha) or not isinstance(size, int) or size < PEEK:
        raise Unusable(_("“{name}” is too small to be a whisper model.").format(name=file), f"{entry}")
    check(cancelled)
    url = f"{SITE}/{repository}/resolve/{commit}/{quote(file)}"
    start = _get(url, opener, {"Range": f"bytes=0-{PEEK - 1}"}, PEEK)
    try:
        ggml.read_header(io.BytesIO(start))
    except ggml.NotWhisper as e:
        raise _refusal(file, e) from None
    stem = Path(file).stem
    name = repository.split("/")[1] + ("" if stem in ("ggml-model", "model") else f" ({stem})")
    custom_id = identifier(sha)
    return Custom(custom_id, name, str(Path(folder) / f"{custom_id}-{Path(file).name}"), sha, size, url, licence)


# -- the list in the settings ------------------------------------------------------------

def add(cfg, custom: Custom) -> None:
    """`custom` at the end of the settings' list (in place of the same model
    added before), and chosen."""
    cfg.custom_models = [*(i for i in cfg.custom_models if i.get("id") != custom.id), custom.to_json()]
    cfg.quality = custom.id


def rename(cfg, key: str, name: str) -> bool:
    """The model `key` shown as `name` (spaces made one); False when the
    name is empty or the model is not there."""
    name = " ".join(name.split())
    if not name or find(cfg.custom_models, key) is None:
        return False
    cfg.custom_models = [{**i, "name": name} if i.get("id") == key else i for i in cfg.custom_models]
    return True


def remove(cfg, key: str) -> Custom | None:
    """The model `key` out of the list, Fast chosen in its place if it was
    chosen; the model removed, None when it was not there."""
    custom = find(cfg.custom_models, key)
    if custom is not None:
        cfg.custom_models = [i for i in cfg.custom_models if i.get("id") != key]
        if cfg.quality == key:
            cfg.quality = "turbo"
    return custom


def present(custom: Custom) -> bool:
    """The file is there with its size (quick: the window asks it)."""
    try:
        return Path(custom.path).stat().st_size == custom.size
    except OSError:
        return False


def managed_file(custom: Custom, folder: str | os.PathLike) -> Path:
    """The file Scriba downloaded for `custom`, worked out from its own
    folder of models and the model's identity (its id begins the name):
    Unusable when the settings point anywhere else, or at a link."""
    folder = Path(folder).resolve()
    name = Path(custom.path).name
    target = folder / name
    refusal = Unusable(_("“{name}” is not in Scriba's folder of models: its file was not deleted.").format(
        name=custom.name), f"{custom.path} against {folder}")
    if not custom.downloaded or not name.startswith(custom.id + "-"):
        raise refusal
    for path in (target, target.with_name(name + models.PART_SUFFIX)):
        if path.is_symlink() or (path.exists() and path.resolve().parent != folder):
            raise refusal
    if Path(custom.path).resolve() != target.resolve():
        raise refusal
    return target


def delete_download(custom: Custom, folder: str | os.PathLike, after: threading.Event | None = None) -> None:
    """The file Scriba downloaded for `custom` into `folder` (its folder of
    models), and its part, deleted once `after` is set (ModelDownloads.forget:
    no transfer of it writes any more; models.delete). A file of the user's
    is never touched: Unusable, and nothing deleted, when the file is not
    Scriba's own in that folder (managed_file); a model of the user's own is
    left alone. TimeoutError when the transfer does not stop."""
    if not custom.downloaded:
        return
    managed_file(custom, folder)
    models.delete(folder, models.files_of(custom.as_model()), after)


def names_in(items, folder: str | os.PathLike) -> set[str]:
    """The names the user's models (the settings' list) take in `folder`,
    the models' folder: their files and their parts (models.in_use).
    Touches the disk (the paths resolved): in a thread."""
    folder = Path(folder).resolve()
    names = set()
    for custom in entries(items):
        path = Path(custom.path)
        if path.resolve().parent == folder:
            names.update(models.files_of(custom.as_model()))
    return names


def look(custom: Custom) -> tuple[bool, str, bool]:
    """What the row of `custom` shows: whether its file is there, and
    when it is, its description or why it cannot be used, and whether it
    can be used. Touches the disk (a share may not answer): in a thread."""
    if not present(custom):
        return False, "", False
    return (True, *state(custom))


def state(custom: Custom) -> tuple[str, bool]:
    """What the row of `custom` says, and whether the model can be used:
    its description, or why it cannot be used. Reads the file: in a thread."""
    try:
        header = usable(custom, "en")
    except Unusable as e:
        return str(e), False
    return describe(header, custom.size), True
