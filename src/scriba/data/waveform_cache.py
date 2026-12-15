# SPDX-License-Identifier: GPL-3.0-or-later
"""An expendable envelope beside its audio, invalidated by the source revision."""

from __future__ import annotations

import json

from . import atomic

VERSION = 1
SUFFIX = ".waveform.json"


def revision(source):
    stat = source.stat()
    return [stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns]


def sidecar(source):
    return source.with_name("." + source.name + SUFFIX)


def read(source, stamp, settings, columns):
    try:
        with sidecar(source).open("rb") as handle:
            # At most two signed 16-bit values per column, plus the header.
            raw = handle.read(24 * columns + 1024)
        version, saved_stamp, saved_settings, envelope = json.loads(raw)
        if (version == VERSION and saved_stamp == stamp and saved_settings == settings
                and 0 < len(envelope) <= columns and all(
                    len(pair) == 2 and all(type(value) is int for value in pair)
                    and -32768 <= pair[0] <= pair[1] <= 32767 for pair in envelope)):
            return tuple(map(tuple, envelope))
    except (OSError, ValueError, TypeError, KeyError):
        return None  # a missing, unreadable or outdated cache is a cache miss
    return None


def write(source, stamp, settings, envelope):
    if revision(source) == stamp:
        data = json.dumps([VERSION, stamp, settings, envelope], separators=(",", ":"))
        atomic.write_bytes(sidecar(source), data.encode("utf-8"))
