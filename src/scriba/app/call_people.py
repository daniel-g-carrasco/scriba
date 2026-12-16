"""What a recording read in its call (Teams or Meet, app/teams.py, kept
by the recorder in the file's tags): how many people, who, and in which
program. The Transcribe page proposes the number and says where it comes
from; the names themselves are proposed for the voices after the
transcription (app/voices.py)."""

from __future__ import annotations

from dataclasses import dataclass

from scriba.core import naming
from scriba.i18n import _, ngettext

from . import meeting_folders

NAMED_IN_ROW = 5            # more names than this: the first four and how many more


@dataclass(frozen=True)
class Read:
    source: str = ""                # naming.TEAMS, naming.MEET; "": a recording older than the tag
    people: int = 0                 # everyone seen in the call, the user included; 0: not read
    names: tuple[str, ...] = ()     # the others, once each (core/naming.py, participants)


def read(media, me: str = "") -> Read | None:
    """What `media` (engines/ffmpeg.Media) read in its call: the number of
    people, the names of the others (who spoke longest first, the
    two-person call's peer, never the user: `me`, Scriba's name for the
    microphone), the program. None when it read nothing: a file not
    recorded by Scriba, a recording without a call."""
    names = tuple(naming.participants(media.named_spans, media.teams_peer, me))
    if media.teams_people < 1 and not names:
        return None
    return Read(media.call_source, max(0, media.teams_people), names)


def proposed_count(chosen: int | None, found: Read | None, remembered: int, most: int) -> int:
    """How many people the Transcribe page proposes, at most `most`: the
    number the user gave for this recording; else the one read in its call
    (it is this recording's); else the settings' (0: automatic)."""
    if chosen is not None:
        return min(chosen, most)
    people = found.people if found is not None else 0
    return min(people or remembered, most)


def said(found: Read, count: int | None = None, *, voices=True) -> tuple[str, str]:
    """The row of the Transcribe page: its title (where the people were
    read) and its subtitle (how many, who, and what becomes of them)."""
    title = {naming.TEAMS: _("Detected in the Teams call"),
             naming.MEET: _("Detected in the Google Meet call")}.get(found.source, _("Detected in the call"))
    facts = []
    if found.people:
        facts.append(ngettext("{n} person, you included", "{n} people, you included", found.people).format(
            n=found.people))
    if found.names:
        facts.append(meeting_folders.names_said(list(found.names), NAMED_IN_ROW))
    if not voices:
        then = _("Voice identification is off.")
    elif count == 0:
        then = _("The app counts the voices it hears")
    elif count is not None:
        then = _("Selected voice count: {count}").format(count=count)
    else:
        then = ""
    if voices and found.names:
        then = (then + " " + _("After the transcription the names are proposed for the voices.")).strip()
    return title, " · ".join(facts) + ("\n" + then if then else "")
