"""Whether the user is muted in the call, from the words of Windows 11's
microphone indicator, and what that does to the transcription.

Windows' own audio sessions do not change when Teams mutes the microphone
(measured on 2026-11-13: the call keeps the device open and reading). The
microphone indicator in the notification area does: on Windows 11 in
Italian its name read "Microfono Audio disattivato: Microsoft Teams" while
muted and "Microfono Audio riattivato: Microsoft Teams" after, then lines
with the shortcut and "App che usano il microfono: ...". A 25-minute log
caught four changes within a second; three readings out of about 1500
failed and came back the second after (app/callmute.py reads it).

On Windows 11 24H2 (build 26100, Italian) the indicator was found again
on 04/12/2026 with another class and a name that begins with the word
"Privacy" before "Microfono in uso da:" (a microphone opened by a program
that cannot be muted from Windows); microphone_line looks past that word.
Whether that build still writes "Audio disattivato" while Teams is muted
is not verified yet: a text without the words gives UNKNOWN.

The English words are NOT verified: "Microphone ... muted / unmuted" is a
guess at Windows 11's English text, and any other text, any other language,
gives UNKNOWN, which changes nothing.

The original microphone track retains the sound. Its muted intervals are
silenced in the listening copy and before transcription.
"""

from __future__ import annotations

MUTED, UNMUTED, UNKNOWN = "muted", "unmuted", "unknown"

MICROPHONE_WORDS = ("microfono", "microphone")     # how the indicator's line about the microphone begins
HEADINGS = ("privacy",)                             # a word before it (build 26100, 04/12/2026)

# the first line of the indicator's name, lower case: (starts with, word, state);
# the first word that matches wins, so "disattivato" is looked for before "attivato"
WORDS = (
    ("microfono", "disattivato", MUTED),        # Windows 11, Italian: measured
    ("microfono", "riattivato", UNMUTED),
    ("microfono", "attivato", UNMUTED),
    ("microphone", "unmuted", UNMUTED),         # English: a guess, not verified
    ("microphone", "muted", MUTED),
)


def microphone_line(name: str | None) -> str:
    """The line of a tray icon's name that speaks of the microphone, lower
    case: its first line, or what follows a heading word ("Privacy") on
    that line or the next; "" when the icon is not the microphone's."""
    lines = [line.strip().lower() for line in (name or "").strip().splitlines() if line.strip()]
    if not lines:
        return ""
    first, words = lines[0], lines[0].split(None, 1)
    if words[0] in HEADINGS:
        # "Privacy Microfono in uso da:" on 04/12/2026; a heading alone on its line is taken too
        first = words[1] if len(words) > 1 else lines[1] if len(lines) > 1 else ""
    return first if first.startswith(MICROPHONE_WORDS) else ""


def state_of(name: str | None) -> str:
    """MUTED, UNMUTED or UNKNOWN from the indicator's name (None: there is
    no indicator, no app uses the microphone)."""
    first = microphone_line(name)
    for start, word, state in WORDS:
        if first.startswith(start) and word in first.replace(":", " ").split():
            return state
    return UNKNOWN


class Reading:
    """The state as it goes: the last valid one kept when a reading fails
    (one in 500 does, and the next is right), UNKNOWN when the indicator is
    not there or its words are not known."""

    def __init__(self) -> None:
        self.state = UNKNOWN

    def read(self, name: str | None) -> str:
        self.state = state_of(name)
        return self.state

    def failed(self) -> str:
        return self.state


Span = tuple[float, "float | None"]


def write_spans(spans) -> str:
    """The stretches as a recording's tag keeps them: "12.3-45.6;78-" (an
    open end: to the end of the recording)."""
    return ";".join(f"{start:g}-{'' if end is None else f'{end:g}'}" for start, end in spans)


def read_spans(text: str | None) -> tuple[Span, ...]:
    """The stretches of write_spans; what cannot be read is left out."""
    out = []
    for part in (text or "").split(";"):
        start, sep, end = part.strip().partition("-")
        try:
            span = (float(start), float(end) if end else None)
        except ValueError:
            continue
        if sep and span[0] >= 0 and (span[1] is None or span[1] > span[0]):
            out.append(span)
    return tuple(out)


def outside(speech: list[tuple[float, float]], muted) -> list[tuple[float, float]]:
    """The speech stretches with the muted stretches taken out (a stretch
    cut in two by a short mute gives two)."""
    out = list(speech)
    for start, end in muted:
        stop = float("inf") if end is None else end
        kept = []
        for s, e in out:
            if e <= start or s >= stop:
                kept.append((s, e))
                continue
            if s < start:
                kept.append((s, start))
            if e > stop:
                kept.append((stop, e))
        out = kept
    return out


def taken(speech: list[tuple[float, float]], muted) -> float:
    """Seconds of speech that `outside` leaves out."""
    return sum(e - s for s, e in speech) - sum(e - s for s, e in outside(speech, muted))
