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

The words are one language's; the look of the call bar is every
language's (bar): the red pill that leaves the call at the right end of
the middle group of buttons, and the microphone, the first button of
that group, red while it is off. The colours and sizes are Meet's design
as known, NOT measured on 04/12/2026 (the pictures of that call were not
read for them): the look decides only where the words say nothing (page),
and is to be checked on a real call.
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

# the call bar at the window's foot: Meet's design as known, not measured (module's note)
BAR_AT_96_DPI = 96                  # the band looked at, from the window's lower edge
LEAVE_HEIGHT_AT_96_DPI = (28, 64)
LEAVE_RATIO = (1.3, 3.5)            # width over height: a pill, wider than the round buttons
FILLED = 0.6                        # of the bounding box covered, for the pill
RED_SHARE = 0.4                     # of a button's points in red: a button in red
GROUP_GAP = 1.5                     # in leave pill's heights: a wider gap ends the middle group
BACKGROUND_DISTANCE = 36            # sum of the channels' differences from the bar's colour
SAMPLE_AT_96_DPI = 2                # one point in two, each way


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


@dataclass(frozen=True)
class Bar:
    """What the call bar looks like: in a call (the leave pill), and the
    user's mute (the microphone button), UNKNOWN when it cannot be told."""
    in_call: bool = False
    mute: str = callmute.UNKNOWN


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


def page(elements: Iterable[Element], window: tuple[int, int, int, int], *, dpi: int = 96,
         look: Bar | None = None) -> Page:
    """What the elements of a Meet window say: in a call (the leave button,
    or the bar's `look`), the user's mute, and the participants' name
    labels with their rectangles (only in a call). A label is a Text
    element with no class, of a label's height, wholly inside the window,
    that is not a clock, the meeting's code, a sentence or a word of the
    page's buttons.

    The button's words, where they are known, are the page's own and
    decide the mute; the look decides where they are not (another
    language, a label renamed): a guess of the colours must not silence
    the user's voice that the words see on."""
    elements = list(elements)
    buttons = [e.name for e in elements if e.kind == BUTTON]
    in_call = any(_is(name, "leave") for name in buttons) or (look is not None and look.in_call)
    mute = callmute.UNKNOWN
    for name in buttons:
        if _is(name, "microphone_off"):
            mute = callmute.MUTED
            break
        if _is(name, "microphone_on"):
            mute = callmute.UNMUTED
            break
    if mute == callmute.UNKNOWN and look is not None:
        mute = look.mute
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


def bar(pixels: bytes, width: int, height: int, stride: int, *, dpi: int = 96) -> Bar:
    """The call bar's look in a top-down BGRA picture of the window.

    The band at the window's foot is sampled, its commonest colour is the
    bar's, and the points of another colour are joined into shapes. A
    call: a red pill (of the leave button's height and proportions, well
    filled, wholly in the band), the rightmost when there are more. The
    buttons level with it and of its height, leftwards with no gap wider
    than GROUP_GAP pills, are the middle group; its first is the
    microphone, muted when red. No pill: no call seen (Bar())."""
    _check_frame(pixels, width, height, stride)
    scale = max(96, dpi) / 96
    step = max(1, round(SAMPLE_AT_96_DPI * scale))
    top = max(0, height - round(BAR_AT_96_DPI * scale))
    xs, ys = range(0, width, step), range(top, height, step)
    if len(xs) < 3 or len(ys) < 3:
        return Bar()

    def colour(x: int, y: int) -> tuple[int, int, int]:
        at = y * stride + x * 4
        return pixels[at + 2], pixels[at + 1], pixels[at]

    counts: dict[tuple[int, int, int], int] = {}
    for y in ys:
        for x in xs:
            red, green, blue = colour(x, y)
            key = (red >> 3, green >> 3, blue >> 3)
            counts[key] = counts.get(key, 0) + 1
    common = max(counts, key=counts.get)
    background = tuple((channel << 3) + 4 for channel in common)

    # 0: the bar, 1: another colour, 2: red
    marks = []
    for y in ys:
        row = []
        for x in xs:
            red, green, blue = colour(x, y)
            if abs(red - background[0]) + abs(green - background[1]) + abs(blue - background[2]) <= BACKGROUND_DISTANCE:
                row.append(0)
            else:
                row.append(2 if red >= 160 and red - green >= 80 and red - blue >= 60 else 1)
        marks.append(row)

    shapes = []          # (left, top, right, bottom, share of red, share of the box filled), in pixels
    seen = [[False] * len(xs) for _ in ys]
    for j, row in enumerate(marks):
        for i, mark in enumerate(row):
            if not mark or seen[j][i]:
                continue
            seen[j][i] = True
            stack, points, reds = [(i, j)], 0, 0
            low_i = high_i = i
            low_j = high_j = j
            while stack:
                a, b = stack.pop()
                points += 1
                reds += marks[b][a] == 2
                low_i, high_i, low_j, high_j = min(low_i, a), max(high_i, a), min(low_j, b), max(high_j, b)
                for c, d in ((a + 1, b), (a - 1, b), (a, b + 1), (a, b - 1)):
                    if 0 <= c < len(xs) and 0 <= d < len(ys) and marks[d][c] and not seen[d][c]:
                        seen[d][c] = True
                        stack.append((c, d))
            box = (high_i - low_i + 1) * (high_j - low_j + 1)
            shapes.append((xs[low_i], ys[low_j], xs[high_i] + step, ys[high_j] + step, reds / points, points / box,
                           low_j == 0))

    shortest, tallest = (round(h * scale) for h in LEAVE_HEIGHT_AT_96_DPI)
    pills = [s for s in shapes
             if s[4] >= 0.5 and s[5] >= FILLED and not s[6] and shortest <= s[3] - s[1] <= tallest
             and LEAVE_RATIO[0] <= (s[2] - s[0]) / (s[3] - s[1]) <= LEAVE_RATIO[1]]
    if not pills:
        return Bar()
    leave = max(pills, key=lambda s: s[0])
    size, middle = leave[3] - leave[1], (leave[1] + leave[3]) / 2
    buttons = sorted((s for s in shapes if s[2] <= leave[0] and 0.6 * size <= s[3] - s[1] <= 1.4 * size
                      and abs((s[1] + s[3]) / 2 - middle) <= size / 3), key=lambda s: s[0], reverse=True)
    group, edge = [], leave[0]
    for shape in buttons:
        if edge - shape[2] > GROUP_GAP * size:
            break
        group.append(shape)
        edge = shape[0]
    if not group:
        return Bar(True)
    return Bar(True, callmute.MUTED if group[-1][4] >= RED_SHARE else callmute.UNMUTED)
