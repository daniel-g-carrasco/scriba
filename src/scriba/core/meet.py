"""Google Meet in a browser: whether a page is in a call, the user's mute
there, the participants' name labels and who speaks, from plain data.

Measured on a real 34-minute call on 2026-12-04 (Chrome Canary, Windows 11
in Italian, 100 % scale):

- the browser's window title is the active tab's: "Meet - <code> - ... -
  Google Chrome"; a meeting with a name of its own would show the name
  instead of the code (not seen: the link had none);
- in the call the page has the button "Esci dalla chiamata"; the waiting
  room has "Partecipa" instead, and no leave button;
- the user's microphone button reads "Disattiva microfono" while it is on
  and "Attiva microfono" while it is off;
- each participant's tile has a Text element with the name alone and no
  class, about 21 px high, on the tile's lower left;
- UI Automation does not say who speaks: the tile of who speaks gets a
  4 px border of RGB 168,199,250 (#A8C7FA). It was there in 252 pictures
  out of 269 and closed around a name label in 230.

Meet does not tell the user's own tile apart in UI Automation, so every
label counts (the user's name too). The English words are a guess, not
verified on an English Meet.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass

from . import callmute

LABEL = "Meet"                      # how people call it, where a program is named

# The words of the page, Italian measured, English declared and not verified.
WORDS = {
    "leave": ("Esci dalla chiamata", "Leave call"),
    "microphone_off": ("Attiva microfono", "Turn on microphone"),     # offered while the microphone is off
    "microphone_on": ("Disattiva microfono", "Turn off microphone"),  # offered while it is on
}
TITLE_PREFIX = "Meet - "
CODE = re.compile(r"[a-z]{3,4}-[a-z]{4}-[a-z]{3,4}")
CLOCK = re.compile(r"\d{1,2}[:.]\d{2}")

BUTTON, TEXT = "button", "text"

# the name label's size at 96 dpi, physical pixels scale with the dpi
LABEL_HEIGHT = (12, 40)
LABEL_LONGEST = 80                  # characters: a longer text is a sentence, not a name

# the border of who speaks
BORDER_RGB = (168, 199, 250)
BORDER_TOLERANCE = 12               # per channel: the Meet blue of buttons, 138,180,248, stays out
BORDER_AT_96_DPI = 4
CORNER_AT_96_DPI = 16               # rounded corners and thickness skipped at each end of a side
SIDE_SHARE = 0.90                   # of a side's straight part in the border's colour
CANDIDATES = 4                      # bands tried on each side, nearest first


@dataclass(frozen=True)
class Element:
    """A UI Automation element of the page: BUTTON, TEXT or another kind,
    its name, its class and its rectangle in physical pixels (left, top,
    right, bottom)."""
    kind: str
    name: str
    class_name: str = ""
    rect: tuple[int, int, int, int] = (0, 0, 0, 0)


@dataclass(frozen=True)
class Page:
    in_call: bool
    mute: str = callmute.UNKNOWN
    labels: tuple[tuple[str, tuple[int, int, int, int]], ...] = ()


def call_title(window_title: str) -> str | None:
    """None when the window does not show a Meet page; else the meeting's
    name, "" when the tab has only the meeting's code (it names nothing)."""
    title = window_title.strip()
    if not title.startswith(TITLE_PREFIX):
        return None
    name = title[len(TITLE_PREFIX):].partition(" - ")[0].strip()
    return "" if CODE.fullmatch(name) else name


def _is(name: str, key: str) -> bool:
    name = " ".join(name.split()).casefold()
    return any(name == word.casefold() or name.startswith(word.casefold() + " ") for word in WORDS[key])


def _known_words() -> set[str]:
    return {word.casefold() for words in WORDS.values() for word in words}


def page(elements: Iterable[Element], window: tuple[int, int, int, int], *, dpi: int = 96) -> Page:
    """What the elements of a Meet window say: in a call (the leave button),
    the user's mute, and the participants' name labels with their
    rectangles (only in a call). A label is a Text element with no class,
    of a label's height, wholly inside the window, that is not a clock, the
    meeting's code, a sentence or a word of the page's buttons."""
    elements = list(elements)
    buttons = [e.name for e in elements if e.kind == BUTTON]
    in_call = any(_is(name, "leave") for name in buttons)
    mute = callmute.UNKNOWN
    for name in buttons:
        if _is(name, "microphone_off"):
            mute = callmute.MUTED
            break
        if _is(name, "microphone_on"):
            mute = callmute.UNMUTED
            break
    if not in_call:
        return Page(False, mute)
    scale = max(96, dpi) / 96
    low, high = LABEL_HEIGHT[0] * scale, LABEL_HEIGHT[1] * scale
    known = _known_words()
    left, top, right, bottom = window
    labels = []
    for element in elements:
        name = " ".join(element.name.split())
        a, b, c, d = element.rect
        if (element.kind != TEXT or element.class_name or not name or len(name) > LABEL_LONGEST
                or not (left <= a < c <= right and top <= b < d <= bottom) or not low <= d - b <= high
                or CLOCK.fullmatch(name) or CODE.fullmatch(name) or name.casefold() in known
                or name.endswith((".", "!", "?"))):
            continue
        labels.append((name, element.rect))
    return Page(True, mute, tuple(labels))


def _check_frame(pixels: bytes, width: int, height: int, stride: int) -> None:
    if width <= 0 or height <= 0 or stride < width * 4 or len(pixels) < stride * height:
        raise ValueError("Invalid BGRA frame dimensions")


def speaking(pixels: bytes, width: int, height: int, stride: int,
             label: tuple[int, int, int, int], *, dpi: int = 96) -> bool:
    """Whether a closed rectangle in the border's colour, of a border's
    thickness, surrounds the name label: the tile of who speaks. Top-down
    BGRA pixels; the label in physical pixels of the same frame.

    Bands of the colour are looked for from the label's middle outwards,
    the nearest CANDIDATES on each side, and each combination is accepted
    only when its four sides are in the colour along their straight part:
    azure pixels of a shared slide or a video, a filled azure area and the
    border of another tile do not make one."""
    _check_frame(pixels, width, height, stride)
    left, top, right, bottom = label
    if not (0 <= left < right <= width and 0 <= top < bottom <= height):
        return False
    scale = max(96, dpi) / 96
    thinnest = max(1, round((BORDER_AT_96_DPI - 2) * scale))
    thickest = round((BORDER_AT_96_DPI + 3) * scale)
    corner = round(CORNER_AT_96_DPI * scale)
    red, green, blue = BORDER_RGB

    def lit(x: int, y: int) -> bool:
        at = y * stride + x * 4
        return (abs(pixels[at] - blue) <= BORDER_TOLERANCE and abs(pixels[at + 1] - green) <= BORDER_TOLERANCE
                and abs(pixels[at + 2] - red) <= BORDER_TOLERANCE)

    def bands(points) -> list[tuple[int, int]]:
        """(outer, middle) of the bands met along the points, nearest first."""
        found, run = [], []
        for position, (x, y) in points:
            if lit(x, y):
                run.append(position)
                continue
            if run and thinnest <= len(run) <= thickest:
                found.append((run[-1], run[len(run) // 2]))
                if len(found) == CANDIDATES:
                    break
            run = []
        else:
            if run and thinnest <= len(run) <= thickest:
                found.append((run[-1], run[len(run) // 2]))
        return found[:CANDIDATES]

    cx, cy = (left + right) // 2, (top + bottom) // 2
    lefts = bands((x, (x, cy)) for x in range(left - 1, -1, -1))
    rights = bands((x, (x, cy)) for x in range(right, width))
    tops = bands((y, (cx, y)) for y in range(top - 1, -1, -1))
    bottoms = bands((y, (cx, y)) for y in range(bottom, height))

    checked: dict[tuple, bool] = {}

    def side(horizontal: bool, at: int, span: range) -> bool:
        """A side's straight part in the colour, with an early no; each
        side is looked at once whatever combination asks for it."""
        key = (horizontal, at, span.start, span.stop)
        if key not in checked:
            allowed, missed = (1 - SIDE_SHARE) * len(span), 0
            for along in span:
                if not (lit(along, at) if horizontal else lit(at, along)):
                    missed += 1
                    if missed > allowed:
                        break
            checked[key] = missed <= allowed
        return checked[key]

    for outer_left, mid_left in lefts:
        for outer_right, mid_right in rights:
            xs = range(outer_left + corner, outer_right - corner + 1)
            if len(xs) < corner:
                continue
            for outer_top, mid_top in tops:
                if not side(True, mid_top, xs):
                    continue
                for outer_bottom, mid_bottom in bottoms:
                    ys = range(outer_top + corner, outer_bottom - corner + 1)
                    if (len(ys) >= corner and side(True, mid_bottom, xs)
                            and side(False, mid_left, ys) and side(False, mid_right, ys)):
                        return True
    return False
