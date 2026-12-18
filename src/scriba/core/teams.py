"""Teams' call window read from its UI Automation elements, tile labels,
border detection and observation counts.

The new Teams (26304, measured on 2026-12-06 in Italian and in English)
gives its call controls AutomationIds that are the same in every language
(IDS): they tell the call, the microphone's button and the participants'
panel. The words (WORDS) are the reserve: the user's mute, which the
microphone's button says only in its name, and the tiles' labels, whose
AutomationIds have not been read yet (a call with other people is needed).
"""
import re
from collections.abc import Iterable
from dataclasses import dataclass

from . import callmute

INSET_AT_96_DPI = 5
MAX_OUTSET = 2
BLUE_MIN = 170
BLUE_EXCESS = 50
SIDE_SHARE = 0.60
EDGE_CONTRAST = 0.20

EXECUTABLE = "ms-teams"             # the program whose windows are read (core/devices.py, program_name)

# UI Automation control type ids
GROUP, IMAGE, MENU_ITEM = 50026, 50006, 50011

# AutomationIds of the call window, measured the same in Italian and in English
IDS = {
    "leave": "hangup-button",                 # in a call: the button that leaves it
    "duration": "call-duration-custom",       # the call's clock
    "microphone": "microphone-button",        # the user's microphone; its state is only in its name
}
ROSTER_ITEM = "calling-roster-item-"          # + the person's id: one per person in the open panel
ROSTER_MIC = "roster-mic-button-"             # + the same id: the person's microphone, named by its state

# Localized accessibility fragments live here alone. The microphone's names
# and the default titles are measured in Italian and in English; the
# tiles' words are verified in Italian only.
WORDS = {
    "own": ("Video personale", "Your video", "Self video"),
    "sharing": ("Contenuto condiviso", "Content shared", "Shared content"),
    "metadata": ("video acceso", "Ha il controllo", "notifiche", "Menu di scelta",
                 "Microfono", "Audio riattivato", "Ha il menu", "video on", "Has producer",
                 "notifications", "Context menu", "Microphone", "Audio unmuted", "Has context menu"),
    "external": ("Esterno sconosciuto", "Non verificato", "Esterno", "Unknown external", "Unverified", "External"),
    "microphone_off": ("Riattiva microfono", "Unmute mic"),     # offered while the microphone is off
    "microphone_on": ("Disattiva microfono", "Mute mic"),       # offered while it is on
    "default_title": ("Riunione con ", "Meeting with "),        # an instant meeting's name, then its organizer
    "no_title": ("Microsoft Teams", "Teams", "Meeting", "Riunione"),
}
# a meeting named by a person read in the call after this many words at
# most ("Riunione con <name>" in any language) has Teams' default name
DEFAULT_TITLE_WORDS = 3


@dataclass(frozen=True)
class Person:
    name: str
    own: bool = False


@dataclass(frozen=True)
class Band:
    share: float
    offset: int
    thickness: int


Bands = tuple[Band | None, Band | None, Band | None, Band | None]
NO_BANDS: Bands = (None, None, None, None)


def strongest_bands(previous: Bands, current: Bands) -> Bands:
    return tuple(new if old is None or (new is not None and new.share > old.share) else old
                 for old, new in zip(previous, current, strict=True))


class ReadingSummary:
    """Counts by minute on the recording timeline, with no names or images."""

    def __init__(self):
        self.minutes: list[dict] = []
        self._bands = NO_BANDS
        self._no_border_since = None
        self.without_border = 0

    def observe(self, at, state, tiles, active, source, covered, border_sides=None, border_bands=None):
        minute = int(at // 60)
        if not self.minutes or self.minutes[-1]["minute"] != minute:
            self.minutes.append({"minute": minute, "states": {}, "max_tiles": 0, "with_border": 0,
                                 "sources": {}, "covered": 0, "uncovered": 0})
            self._bands = NO_BANDS
        row = self.minutes[-1]
        states = row["states"]
        states[state] = states.get(state, 0) + 1
        row["max_tiles"] = max(row["max_tiles"], tiles)
        row["with_border"] += int(active)
        sources = row["sources"]
        if source in ("print-window", "screen"):
            sources[source] = sources.get(source, 0) + 1
        if covered is not None:
            row["covered" if covered else "uncovered"] += 1
        if border_sides is not None:
            previous = row.get("border_side_max", (0.0, 0.0, 0.0, 0.0))
            row["border_side_max"] = [round(max(old, new), 4) for old, new in zip(previous, border_sides, strict=True)]
        if border_bands is not None:
            self._bands = strongest_bands(self._bands, border_bands)
            row["border_side_offset"] = [band.offset if band else None for band in self._bands]
            row["border_side_thickness"] = [band.thickness if band else None for band in self._bands]

        if state != "ready" or not tiles or active:
            self.interrupt()
        else:
            if self._no_border_since is None:
                self._no_border_since = at
            self.without_border = int((at - self._no_border_since) // 60)

    def interrupt(self):
        self._no_border_since = None
        self.without_border = 0


def _fold(text: str) -> str:
    return " ".join(text.split()).casefold()


def tile_name(text: str, known: Iterable[str] = ()) -> Person | None:
    """The person of a tile's label, by its words; in a language without
    them, a label that begins with a name of the participants' panel
    (`known`) and a comma is that person's tile."""
    text = text.strip()
    if not text or text.casefold().startswith(tuple(s.casefold() for s in WORDS["sharing"])):
        return None
    own = False
    for prefix in WORDS["own"]:
        if text.casefold().startswith(prefix.casefold() + ","):
            own, text = True, text[len(prefix) + 1:].strip()
            break
    pattern = r",\s*(?:" + "|".join(re.escape(s) for s in WORDS["metadata"]) + ")"
    match = re.search(pattern, text, flags=re.IGNORECASE)
    if match is None:
        folded = _fold(text)
        for name in sorted(known, key=len, reverse=True):
            if name and folded.startswith(_fold(name) + ","):
                return Person(name, own)
        return None
    name = text[:match.start()].strip()
    for suffix in WORDS["external"]:
        if name.casefold().endswith(" " + suffix.casefold()):
            name = name[:-len(suffix)].strip()
            break
    return Person(name, own) if name else None


def roster_name(text: str, microphone: str = "", labels: Iterable[str] = ()) -> str:
    """The display name of a person in the participants' panel, from the
    item's name "<name>, <role>, <state>". The role and the state are in
    the app's language, so they are left out by position: the state is
    the person's microphone image's name (`microphone`); a name with a
    comma in it is kept whole when a tile's label (`labels`) has it; else
    the name is the first part."""
    parts = [part.strip() for part in text.split(",")]
    if len(parts) > 1 and microphone and _fold(parts[-1]) == _fold(microphone):
        parts.pop()
    folded = {_fold(label) for label in labels}
    for end in range(len(parts), 1, -1):
        whole = ", ".join(parts[:end])
        if _fold(whole) in folded:
            return whole
    return parts[0]


def microphone_mute(name: str) -> str:
    """The user's mute from the name of the microphone's button: the button
    offers the other state, and gives no state of its own (measured)."""
    folded = _fold(name)
    for key, state in (("microphone_off", callmute.MUTED), ("microphone_on", callmute.UNMUTED)):
        if folded in {_fold(word) for word in WORDS[key]}:
            return state
    return callmute.UNKNOWN


def window_title(text: str) -> str:
    """The meeting's part of a Teams window's title ("<meeting> | Microsoft
    Teams"); "" when it is only the program's name."""
    title = re.split(r"\s+(?:[|–-])\s+(?:Microsoft )?Teams\b", text, maxsplit=1,
                     flags=re.IGNORECASE)[0].strip()
    return "" if _fold(title) in {_fold(word) for word in WORDS["no_title"]} else title


def default_title(title: str, names: Iterable[str] = ()) -> bool:
    """Whether a meeting's title is Teams' default name for an instant
    meeting ("Riunione con <organizer>"), which says nothing: in any
    language a few words and then the name of a person read in the call
    (the user included); else by the measured words. A title that is a
    name alone is a call's (recorder.py turns it into "Call with")."""
    folded = _fold(title)
    if folded.startswith(tuple(_fold(word) + " " for word in WORDS["default_title"])):
        return True
    for name in names:
        name = _fold(name)
        if name and folded.endswith(" " + name):
            words = folded[:-len(name)].split()
            if 1 <= len(words) <= DEFAULT_TITLE_WORDS:
                return True
    return False


@dataclass(frozen=True)
class Element:
    """A UI Automation element of the Teams window: its AutomationId, its
    control type, and, where `wanted`, its name and its rectangle in
    physical pixels (left, top, right, bottom)."""
    automation_id: str
    kind: int
    name: str = ""
    rect: tuple[int, int, int, int] = (0, 0, 0, 0)


def wanted(automation_id: str, kind: int) -> bool:
    """Whether the reading needs the element's name and rectangle: the
    microphone's button, the panel's people, and the tiles' kinds."""
    return (automation_id == IDS["microphone"] or automation_id.startswith((ROSTER_ITEM, ROSTER_MIC))
            or kind in (MENU_ITEM, IMAGE))


@dataclass(frozen=True)
class Window:
    """What the Teams window says: in a call, the user's mute, the tiles
    with their people, and the names in the participants' panel when the
    user has opened it (Scriba never opens it)."""
    in_call: bool = False
    mute: str = callmute.UNKNOWN
    tiles: tuple[tuple[Person, tuple[int, int, int, int]], ...] = ()
    roster: tuple[str, ...] = ()

    @property
    def own(self) -> tuple[str, ...]:
        return tuple(dict.fromkeys(person.name for person, _rect in self.tiles if person.own))

    @property
    def remote_names(self) -> tuple[str, ...]:
        """The others: the tiles' and, when the user's own tile tells the
        user apart (the panel does not mark the user), the panel's."""
        own = {_fold(name) for name in self.own}
        names = [person.name for person, _rect in self.tiles if not person.own]
        if own:
            names += [name for name in self.roster if _fold(name) not in own]
        unique = {}
        for name in names:
            unique.setdefault(_fold(name), name)
        return tuple(unique.values())

    @property
    def people(self) -> int:
        tiles = len({_fold(person.name) for person, _rect in self.tiles if not person.own}) + bool(self.own)
        return max(tiles, len(self.roster))

    @property
    def names(self) -> tuple[str, ...]:
        """Every person read, the user too: for the default title."""
        return tuple(dict.fromkeys((*self.own, *self.remote_names, *self.roster)))


TILE_MIN = (60, 40)                 # physical pixels: a smaller labelled image is not a tile


def window(elements: Iterable[Element]) -> Window:
    """The Teams window from its elements. In a call by the leave button,
    or by the call's clock with the microphone's button together; the mute
    by the microphone's name where it is known."""
    elements = list(elements)
    ids = {element.automation_id for element in elements}
    in_call = IDS["leave"] in ids or {IDS["duration"], IDS["microphone"]} <= ids
    mute = next((microphone_mute(element.name) for element in elements
                 if element.automation_id == IDS["microphone"]), callmute.UNKNOWN)
    states = {element.automation_id[len(ROSTER_MIC):]: element.name for element in elements
              if element.automation_id.startswith(ROSTER_MIC)}
    labelled = [element for element in elements if element.kind in (MENU_ITEM, IMAGE)
                and element.rect[2] - element.rect[0] >= TILE_MIN[0]
                and element.rect[3] - element.rect[1] >= TILE_MIN[1]]
    by_words = [person.name for element in labelled if (person := tile_name(element.name)) is not None]
    roster = tuple(dict.fromkeys(
        roster_name(element.name, states.get(element.automation_id[len(ROSTER_ITEM):], ""), by_words)
        for element in elements if element.automation_id.startswith(ROSTER_ITEM) and element.name.strip()))
    tiles = tuple((person, element.rect) for element in labelled
                  if (person := tile_name(element.name, roster)) is not None)
    return Window(in_call, mute, tiles, roster)


UNRECOGNISED_AFTER = 60             # seconds


class Unrecognised:
    """A call Teams is in and its window does not show: Teams holds a
    microphone while its windows are read and none has the call's controls
    (IDS), for UNRECOGNISED_AFTER seconds in a row with the computer's
    sound heard in them, in a recording that never read a call there. That
    is how a Teams whose controls changed their ids looks from here (an
    update): "no call", with no error at all. A ringing call or the device
    test hold the microphone for less, the screen before joining plays
    nothing (not measured: the sound is asked for that); a call read once
    proves the ids, and what follows is Teams keeping the microphone after
    it. `found` while it lasts."""

    def __init__(self) -> None:
        self.known = False          # a call was read in the window: its controls are the known ones
        self.found = False
        self._since: float | None = None
        self._told = False

    def look(self, at: float, state: str, in_call: bool, microphone: bool, sound: float | None) -> bool:
        """`state` and `in_call` of the window's last reading (app/teams.py),
        `microphone`: Teams has one open now, `sound`: when the computer's
        sound was last heard. True once in a recording, the moment it is
        found."""
        self.known = self.known or in_call
        if self.known or state != "no-meeting" or not microphone:
            self._since, self.found = None, False
            return False
        if self._since is None:
            self._since = at
        self.found = at - self._since >= UNRECOGNISED_AFTER and sound is not None and sound >= self._since
        first, self._told = self.found and not self._told, self._told or self.found
        return first


@dataclass(frozen=True)
class Border:
    sides: tuple[float, float, float, float]
    active: bool
    bands: Bands = NO_BANDS


def _strongest_band(shares: list[float], first_offset: int) -> Band | None:
    best = None
    start, peak = 0, 0.0
    for offset, share in enumerate(shares, start=first_offset):
        if share >= SIDE_SHARE:
            if not peak:
                start = offset
            peak = max(peak, share)
            continue
        if peak - share >= EDGE_CONTRAST and (best is None or peak > best.share):
            best = Band(peak, start, offset - start)
        peak = 0.0
    return best


def border(pixels: bytes, width: int, height: int, stride: int,
           rectangle: tuple[int, int, int, int], *, dpi: int = 96) -> Border:
    """Top-down BGRA pixels, rectangle in physical pixels (left, top, right, bottom).

    A clipped tile cannot supply three reliable sides, so is never active.
    Side order is top, bottom, left, right. Offsets are signed physical pixels
    from the tile's outermost row or column, positive toward its interior.
    A band must end with a sharp drop in blue before it can count as an edge.
    """
    if width <= 0 or height <= 0 or stride < width * 4 or len(pixels) < stride * height:
        raise ValueError("Invalid BGRA frame dimensions")
    left, top, right, bottom = rectangle
    dpi = max(96, dpi)
    inset = round(INSET_AT_96_DPI * dpi / 96)
    outset = min(MAX_OUTSET, round(dpi / 96))
    if (left < 0 or top < 0 or right > width or bottom > height
            or min(right - left, bottom - top) <= 2 * inset):
        return Border((0.0, 0.0, 0.0, 0.0), False)

    def blue_share(start, length, step):
        lit = 0
        for at in range(start, start + length * step, step):
            blue = pixels[at]
            lit += blue > BLUE_MIN and blue - max(pixels[at + 1], pixels[at + 2]) > BLUE_EXCESS
        return lit / length

    def horizontal(y):
        return blue_share(y * stride + left * 4, right - left, 4)

    def vertical(x):
        return blue_share(top * stride + x * 4, bottom - top, stride)

    def side(sample, origin, direction, available_outside):
        first_offset = -min(outset, available_outside)
        # One extra sample lets a band end at the last searched position.
        shares = [sample(origin + direction * offset) for offset in range(first_offset, inset + 2)]
        return max(shares[:-1]), _strongest_band(shares, first_offset)

    measures = (
        side(horizontal, top, 1, top),
        side(horizontal, bottom - 1, -1, height - bottom),
        side(vertical, left, 1, left),
        side(vertical, right - 1, -1, width - right),
    )
    shares, bands = zip(*measures, strict=True)
    return Border(shares, sum(band is not None for band in bands) >= 3, bands)
