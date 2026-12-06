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

The indicator's phrases are Windows' own resources, so they are read
from the system in the language it shows (app/callmute.py,
system_phrases; on 06/12/2026, Windows 11 26100 in Italian, the package
MicrosoftWindows.Client.Core, map SystemTray/Resources, gave
MicrophoneMutedPrefix "Audio disattivato: ", MicrophoneUnmutedPrefix
"Audio riattivato: ", PrivacyTooltipMicInUseBy "Microfono in uso da:" and
PrivacyTooltipAppsUsingMic "App che usano il microfono:"). Those Phrases
come first, in any language; the tables below are the reserve where the
system's cannot be read (an older Windows, a resource renamed). Their
English words are NOT verified, and any text that neither knows gives
UNKNOWN, which changes nothing.

The original microphone track retains the sound. Its muted intervals are
silenced in the listening copy and before transcription.
"""

from __future__ import annotations

from dataclasses import dataclass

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


def _words(text: str) -> tuple[str, ...]:
    """A phrase as words, lower case, its colons dropped: how the indicator's
    text and the system's phrases are compared, word by word ("muted" is
    then not found in "unmuted")."""
    return tuple(text.casefold().replace(":", " ").split())


def _within(words: tuple[str, ...], phrase: tuple[str, ...]) -> bool:
    size = len(phrase)
    return bool(size) and any(words[at:at + size] == phrase for at in range(len(words) - size + 1))


@dataclass(frozen=True)
class Phrases:
    """The indicator's phrases as the system words them, each a tuple of
    words (_words): `muted` and `unmuted` before the call program's name,
    `microphone` the other phrases only the microphone's indicator shows."""
    muted: tuple[tuple[str, ...], ...] = ()
    unmuted: tuple[tuple[str, ...], ...] = ()
    microphone: tuple[tuple[str, ...], ...] = ()

    @classmethod
    def of(cls, muted=(), unmuted=(), microphone=()) -> Phrases:
        """From the system's texts; an empty one is left out."""
        def kept(texts):
            return tuple(words for words in map(_words, texts) if words)
        return cls(kept(muted), kept(unmuted), kept(microphone))


NO_PHRASES = Phrases()


def microphone_line(name: str | None, phrases: Phrases = NO_PHRASES) -> str:
    """The line of a tray icon's name that speaks of the microphone's
    state, lower case; "" when the icon is not the microphone's.

    With the system's phrases, the icon is the microphone's when a line
    has one of the phrases only that indicator shows ("Microfono in uso
    da:", "App che usano il microfono:"): a speaker's "audio disattivato"
    does not make one. Its first line is the state's, with the next when
    the first is a heading alone. Without them: the first line, or what
    follows a heading word ("Privacy"), when it begins with "microfono" or
    "microphone"."""
    lines = [line.strip().lower() for line in (name or "").strip().splitlines() if line.strip()]
    if not lines:
        return ""
    if any(_within(_words(line), phrase) for line in lines for phrase in phrases.microphone):
        return " ".join(lines[:2]) if len(lines[0].split()) == 1 else lines[0]
    first, words = lines[0], lines[0].split(None, 1)
    if words[0] in HEADINGS:
        # "Privacy Microfono in uso da:" on 04/12/2026; a heading alone on its line is taken too
        first = words[1] if len(words) > 1 else lines[1] if len(lines) > 1 else ""
    return first if first.startswith(MICROPHONE_WORDS) else ""


def state_of(name: str | None, phrases: Phrases = NO_PHRASES) -> str:
    """MUTED, UNMUTED or UNKNOWN from the indicator's name (None: there is
    no indicator, no app uses the microphone): the system's phrases first,
    then the tables."""
    first = microphone_line(name, phrases)
    words = _words(first)
    for found, state in ((phrases.muted, MUTED), (phrases.unmuted, UNMUTED)):
        if any(_within(words, phrase) for phrase in found):
            return state
    for start, word, state in WORDS:
        if first.startswith(start) and word in words:
            return state
    return UNKNOWN


class Reading:
    """The state as it goes: the last valid one kept when a reading fails
    (one in 500 does, and the next is right), UNKNOWN when the indicator is
    not there or its words are not known."""

    def __init__(self, phrases: Phrases = NO_PHRASES) -> None:
        self.state = UNKNOWN
        self.phrases = phrases

    def read(self, name: str | None) -> str:
        self.state = state_of(name, self.phrases)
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
