"""Google Meet in a browser, with invented pages and synthetic pictures: the
call told from a video, the mute, the name labels, who speaks, and the
browser as the call program from start to end."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

import _setup  # noqa: F401
from scriba.core import callend, callmute, devices, meet
from scriba.core.meet import BUTTON, TEXT, Element

WINDOW = (0, 0, 1920, 1032)
DARK = (32, 33, 36)
AZURE = meet.BORDER_RGB
GOOGLE_BLUE = (138, 180, 248)
CHROME = r"C:\Program Files\Google\Chrome\Application\chrome.exe"


class Frame:
    """A top-down BGRA picture to draw rectangles on."""

    def __init__(self, width, height, colour=DARK):
        self.width, self.height = width, height
        self.pixels = bytearray(bytes((colour[2], colour[1], colour[0], 255)) * width * height)

    def fill(self, left, top, right, bottom, colour):
        pixel = bytes((colour[2], colour[1], colour[0], 255))
        for y in range(top, bottom):
            at = (y * self.width + left) * 4
            self.pixels[at:at + (right - left) * 4] = pixel * (right - left)

    def outline(self, left, top, right, bottom, thickness, colour=AZURE, sides="tblr"):
        if "t" in sides:
            self.fill(left, top, right, top + thickness, colour)
        if "b" in sides:
            self.fill(left, bottom - thickness, right, bottom, colour)
        if "l" in sides:
            self.fill(left, top, left + thickness, bottom, colour)
        if "r" in sides:
            self.fill(right - thickness, top, right, bottom, colour)

    def speaking(self, label, dpi=96):
        return meet.speaking(bytes(self.pixels), self.width, self.height, self.width * 4, label, dpi=dpi)


def presentation(frame, left, top, right, bottom):
    """A shared slide full of azure: a filled box, scattered dots, thin and
    thick lines, and a closed azure box of a border's size around nothing."""
    frame.fill(left, top, right, bottom, (250, 250, 250))
    frame.fill(left + 10, top + 10, left + 60, top + 50, AZURE)
    for x in range(left + 70, right - 10, 7):
        for y in range(top + 10, bottom - 10, 11):
            frame.fill(x, y, x + 2, y + 2, AZURE)
    frame.fill(left + 5, bottom - 30, right - 5, bottom - 26, AZURE)
    frame.outline(left + 20, top + 60, right - 20, bottom - 40, 4)


GREY = (60, 64, 67)
RED = (234, 67, 53)
WHITE = (232, 234, 237)


def call_bar(frame, *, muted=False, camera_off=False, scale=1.0, colour=RED):
    """A made-up call bar at the frame's foot, after Meet's design: the
    clock on the left, the middle group (microphone, camera, two more,
    the leave pill), icons on the right. Not a picture of a real Meet."""
    def at(value):
        return round(value * scale)
    bottom = frame.height - at(20)
    top = bottom - at(40)
    frame.fill(at(24), top + at(12), at(60), top + at(28), WHITE)              # the clock
    x = frame.width // 2 - at(200)
    for index in range(4):
        red = (index == 0 and muted) or (index == 1 and camera_off)
        frame.fill(x, top, x + at(40), bottom, colour if red else GREY)
        frame.fill(x + at(14), top + at(12), x + at(26), top + at(28), WHITE)  # the icon
        x += at(48)
    frame.fill(x, top, x + at(64), bottom, colour)                              # leave
    frame.fill(x + at(24), top + at(16), x + at(40), top + at(24), WHITE)
    frame.fill(frame.width - at(60), top + at(10), frame.width - at(40), top + at(30), WHITE)


def look(frame, dpi=96):
    return meet.bar(bytes(frame.pixels), frame.width, frame.height, frame.width * 4, dpi=dpi)


class PageTest(unittest.TestCase):
    def test_the_window_title_names_a_meet_page_and_a_bare_code_is_no_title(self):
        self.assertEqual(meet.call_title("Meet - abc-defg-hij - Registrazione con videocamera e microfono - "
                                         "Google Chrome Canary"), "")
        self.assertEqual(meet.call_title("Meet - Weekly planning - Google Chrome"), "Weekly planning")
        self.assertIsNone(meet.call_title("Video of a meeting - YouTube - Google Chrome"))
        self.assertIsNone(meet.call_title("Google Meet - Google Chrome"))

    def test_the_leave_button_tells_a_call_from_the_waiting_room(self):
        waiting = [Element(BUTTON, "Partecipa"), Element(BUTTON, "Usa microfono e videocamera"),
                   Element(BUTTON, "Disattiva microfono"), Element(TEXT, "Ada Example", "", (10, 900, 120, 921))]
        self.assertEqual(meet.page(waiting, WINDOW), meet.Page(False, callmute.UNMUTED))
        self.assertTrue(meet.page([*waiting, Element(BUTTON, "Esci dalla chiamata")], WINDOW).in_call)
        self.assertTrue(meet.page([Element(BUTTON, "Leave call")], WINDOW).in_call)

    def test_the_microphone_button_says_the_users_mute(self):
        def mute(*names):
            return meet.page([Element(BUTTON, "Esci dalla chiamata"), *(Element(BUTTON, n) for n in names)],
                             WINDOW).mute
        self.assertEqual(mute("Disattiva microfono"), callmute.UNMUTED)
        self.assertEqual(mute("Attiva microfono"), callmute.MUTED)
        self.assertEqual(mute("Attiva microfono (CTRL + D)"), callmute.MUTED)
        self.assertEqual(mute("Turn on microphone"), callmute.MUTED)          # English: a guess
        # another participant's microphone, offered to a host, is not the user's
        self.assertEqual(mute("Disattiva il microfono di Ada Example"), callmute.UNKNOWN)
        self.assertEqual(mute(), callmute.UNKNOWN)

    def test_only_the_name_labels_are_participants(self):
        elements = [
            Element(BUTTON, "Esci dalla chiamata"),
            Element(TEXT, "Ada Example", "", (33, 908, 143, 929)),
            Element(TEXT, "CORA EXAMPLE", "", (666, 908, 829, 929)),
            Element(TEXT, "Vela Example - Fictional Studio", "", (1299, 908, 1457, 929)),
            Element(TEXT, "17:16", "", (24, 109, 61, 129)),                       # the clock
            Element(TEXT, "abc-defg-hij", "Qp8KI NqmFAd", (85, 79, 182, 159)),     # the code
            Element(TEXT, "abc-defg-hij", "", (85, 100, 182, 121)),
            Element(TEXT, "Ada Example (Presentazione)", "rZQFfc EGLcVc", (1529, 120, 1777, 140)),
            Element(TEXT, "Gli altri potrebbero ancora vedere il tuo video completo.", "", (1435, 900, 1752, 916)),
            Element(TEXT, "Esci dalla chiamata", "", (1168, 940, 1272, 955)),     # a tooltip
            Element(TEXT, "protetto da ", "", (1936, 980, 2003, 995)),            # outside the window
            Element(TEXT, "La videocamera è attivata", "", (-9999, 0, -9830, 18)),
            Element(TEXT, "A title far too high", "", (300, 300, 600, 400)),
        ]
        labels = meet.page(elements, WINDOW).labels
        self.assertEqual([name for name, _rect in labels], ["Ada Example", "CORA EXAMPLE",
                                                            "Vela Example - Fictional Studio"])
        self.assertEqual(labels[0][1], (33, 908, 143, 929))

    def test_labels_scale_with_the_dpi(self):
        label = Element(TEXT, "Ada Example", "", (66, 1816, 286, 1858))      # 42 px high at 200 %
        elements = [Element(BUTTON, "Esci dalla chiamata"), label]
        self.assertEqual(meet.page(elements, (0, 0, 3840, 2064), dpi=96).labels, ())
        self.assertEqual(len(meet.page(elements, (0, 0, 3840, 2064), dpi=192).labels), 1)


class SpeakingTest(unittest.TestCase):
    LABEL = (32, 150, 120, 170)

    def setUp(self):
        self.frame = Frame(300, 200)

    def test_a_closed_border_around_the_label_is_who_speaks(self):
        self.frame.outline(20, 20, 280, 185, 4)
        self.assertTrue(self.frame.speaking(self.LABEL))

    def test_no_border_or_an_open_one_is_nobody(self):
        self.assertFalse(self.frame.speaking(self.LABEL))
        self.frame.outline(20, 20, 280, 185, 4, sides="tbl")
        self.assertFalse(self.frame.speaking(self.LABEL))

    def test_meets_other_blue_and_a_filled_azure_area_are_no_border(self):
        self.frame.outline(20, 20, 280, 185, 4, GOOGLE_BLUE)
        self.assertFalse(self.frame.speaking(self.LABEL))
        frame = Frame(300, 200, AZURE)
        frame.fill(40, 40, 260, 165, DARK)                  # 20 px of azure all round: too thick for a border
        self.assertFalse(frame.speaking(self.LABEL))

    def test_rounded_corners_and_the_speaking_icon_do_not_spoil_the_border(self):
        self.frame.outline(20, 20, 280, 185, 4)
        for corner in ((20, 20), (276, 20), (20, 181), (276, 181)):
            self.frame.fill(*corner, corner[0] + 4, corner[1] + 4, DARK)
        self.frame.fill(240, 26, 270, 40, (200, 210, 230))   # the icon in the upper right, inside the border
        self.assertTrue(self.frame.speaking(self.LABEL))

    def test_the_border_scales_with_the_dpi(self):
        frame = Frame(600, 400)
        frame.outline(40, 40, 560, 370, 8)
        label = (64, 300, 240, 340)
        self.assertTrue(frame.speaking(label, dpi=192))
        self.assertFalse(frame.speaking(label, dpi=96))      # 8 px is too thick for 100 %

    def test_the_border_of_the_tile_beside_names_only_its_own_participant(self):
        frame = Frame(620, 200)
        frame.outline(10, 20, 300, 185, 4)                   # the left tile speaks
        speaker, other = (22, 150, 110, 170), (332, 150, 420, 170)
        self.assertTrue(frame.speaking(speaker))
        self.assertFalse(frame.speaking(other))

    def test_an_azure_presentation_names_nobody_and_hides_no_speaker(self):
        frame = Frame(900, 300)
        presentation(frame, 10, 10, 590, 290)
        listener, speaker = (622, 110, 700, 128), (622, 260, 700, 278)
        frame.outline(610, 160, 890, 290, 4)                 # the lower tile on the right speaks
        # azure in every direction from the listener's label, closing no rectangle around it
        for x in range(615, 880, 9):
            frame.fill(x, 40, x + 2, 42, AZURE)
        frame.fill(860, 20, 864, 140, AZURE)
        self.assertFalse(frame.speaking(listener))
        self.assertTrue(frame.speaking(speaker))

    def test_a_label_outside_the_picture_is_nobody(self):
        self.frame.outline(20, 20, 280, 185, 4)
        self.assertFalse(self.frame.speaking((-5, 150, 40, 170)))
        with self.assertRaises(ValueError):
            meet.speaking(b"", 10, 10, 40, self.LABEL)


class BarTest(unittest.TestCase):
    """The call bar's look, on made-up pictures (call_bar)."""

    def test_the_red_pill_is_the_call_and_a_red_first_button_the_mute(self):
        frame = Frame(1200, 700)
        call_bar(frame)
        self.assertEqual(look(frame), meet.Bar(True, callmute.UNMUTED))
        call_bar(frame, muted=True)
        self.assertEqual(look(frame), meet.Bar(True, callmute.MUTED))

    def test_the_camera_off_alone_is_not_the_microphone_off(self):
        frame = Frame(1200, 700)
        call_bar(frame, camera_off=True)
        self.assertEqual(look(frame), meet.Bar(True, callmute.UNMUTED))
        call_bar(frame, muted=True, camera_off=True)
        self.assertEqual(look(frame), meet.Bar(True, callmute.MUTED))

    def test_another_red_works_as_well(self):
        # a deeper red than the design's, as a newer Meet could draw it
        frame = Frame(1200, 700)
        call_bar(frame, muted=True, colour=(200, 50, 40))
        self.assertEqual(look(frame), meet.Bar(True, callmute.MUTED))

    def test_without_the_pill_there_is_no_call(self):
        waiting = Frame(1200, 700, (255, 255, 255))
        waiting.fill(500, 300, 540, 340, RED)                    # the preview's microphone, off
        waiting.fill(560, 640, 680, 680, GOOGLE_BLUE)            # "join", a blue pill
        self.assertEqual(look(waiting), meet.Bar())
        self.assertEqual(look(Frame(1200, 700)), meet.Bar())

    def test_a_red_video_reaching_into_the_band_is_no_pill(self):
        frame = Frame(1200, 700)
        frame.fill(100, 300, 400, 690, RED)                      # a red picture down to the foot
        self.assertEqual(look(frame), meet.Bar())
        frame.fill(700, 560, 760, 600, RED)                      # a red pill-sized box above the bar
        self.assertEqual(look(frame), meet.Bar())

    def test_a_pill_with_no_buttons_beside_is_a_call_with_the_mute_unknown(self):
        frame = Frame(1200, 700)
        frame.fill(600, 640, 664, 680, RED)
        self.assertEqual(look(frame), meet.Bar(True, callmute.UNKNOWN))

    def test_the_bar_scales_with_the_dpi(self):
        frame = Frame(2400, 1400)
        call_bar(frame, muted=True, scale=2)
        self.assertEqual(look(frame, dpi=192), meet.Bar(True, callmute.MUTED))
        self.assertEqual(look(frame, dpi=96), meet.Bar())       # at 96 dpi the pill is too tall

    def test_the_words_decide_where_they_are_known_and_the_look_elsewhere(self):
        label = Element(TEXT, "Ada Example", "", (33, 908, 143, 929))
        muted, on = meet.Bar(True, callmute.MUTED), meet.Bar(True, callmute.UNMUTED)
        known = [Element(BUTTON, "Esci dalla chiamata"), Element(BUTTON, "Disattiva microfono"), label]
        self.assertEqual(meet.page(known, WINDOW, look=muted).mute, callmute.UNMUTED)
        # a page in a language the tables do not know (made-up words)
        other = [Element(BUTTON, "Zorvat"), Element(BUTTON, "Mikro plen (Ctrl + D)"), label]
        self.assertEqual(meet.page(other, WINDOW), meet.Page(False))
        page = meet.page(other, WINDOW, look=muted)
        self.assertEqual((page.in_call, page.mute, [n for n, _r in page.labels]), (True, callmute.MUTED, ["Ada Example"]))
        self.assertEqual(meet.page(other, WINDOW, look=on).mute, callmute.UNMUTED)
        self.assertFalse(meet.page(other, WINDOW, look=meet.Bar()).in_call)

    def test_a_full_window_is_read_in_a_fraction_of_a_reading(self):
        import time
        frame = Frame(1936, 1048)
        call_bar(frame, muted=True)
        began = time.perf_counter()
        self.assertEqual(look(frame), meet.Bar(True, callmute.MUTED))
        self.assertLess(time.perf_counter() - began, 0.4)       # a reading every 0.5 s


class BrowserCallTest(unittest.TestCase):
    def test_a_browser_is_a_call_program_only_once_seen_in_a_meet_call(self):
        mic = devices.Device("mic", "Headset", devices.INPUT, programs=(CHROME,))
        self.assertEqual(devices.call_program(mic), "")
        self.assertEqual(devices.call_program(mic, {"chrome"}), "Meet")
        self.assertEqual(devices.call_program(mic, {"msedge"}), "")

    def test_the_microphone_meet_opens_is_followed(self):
        recorded = devices.Device("built-in", "Microphone", devices.INPUT)
        headset = devices.Device("headset", "Headset", devices.INPUT, programs=(CHROME,))
        follow = devices.Follow()
        for _look in range(devices.FOLLOW_AFTER):
            self.assertIsNone(follow.look([recorded, headset], recorded.id))
        self.assertIsNone(follow.look([recorded, headset], recorded.id, {"chrome"}))
        self.assertEqual(follow.look([recorded, headset], recorded.id, {"chrome"}), headset)


LEAVE, MIC_OFF = Element(BUTTON, "Esci dalla chiamata"), Element(BUTTON, "Attiva microfono")


def meet_reader(elements, frame, title="Meet - Weekly planning - Google Chrome"):
    from scriba.app import teams
    reader = teams.Reader.__new__(teams.Reader)
    reader.names = True
    reader._user32 = Mock()
    reader._user32.IsIconic.return_value = False
    reader._user32.GetDpiForWindow.return_value = 96
    reader._call_windows = lambda: [(321, "chrome")]
    reader._window_text = lambda _hwnd: title
    reader._window, reader._policy = None, teams.CapturePolicy()
    reader._rect = lambda _hwnd: (100, 50, 100 + frame.width, 50 + frame.height)
    reader._meet_elements = lambda hwnd: (list(elements), reader._rect(hwnd), 96)
    reader._uncovered = lambda _hwnd, _rect: True
    reader._capture = Mock(return_value=bytes(frame.pixels))
    return reader


class ReaderTest(unittest.TestCase):
    def test_a_meet_window_gives_names_speaker_title_and_mute(self):
        frame = Frame(620, 200)
        frame.outline(10, 20, 300, 185, 4)
        elements = [LEAVE, MIC_OFF, Element(TEXT, "Ada Example", "", (122, 200, 210, 220)),
                    Element(TEXT, "Cora Example", "", (432, 200, 520, 220))]
        reader = meet_reader(elements, frame)
        reading = reader.read()
        self.assertEqual((reading.state, reading.active, reading.people), ("ready", ("Ada Example",), 2))
        self.assertEqual(reading.remote_names, ("Ada Example", "Cora Example"))
        self.assertEqual((reading.title, reading.browser, reading.mute), ("Weekly planning", "chrome", callmute.MUTED))
        self.assertIsNone(reading.border_sides)
        self.assertEqual(reader._capture.call_count, 2)          # one frame: the window's and the screen's

    def test_a_meet_page_out_of_the_call_is_no_meeting(self):
        reading = meet_reader([Element(BUTTON, "Disattiva microfono")], Frame(10, 10)).read()
        self.assertEqual(reading.state, "no-meeting")

    def test_without_names_the_call_and_the_mute_are_still_read(self):
        reader = meet_reader([LEAVE, MIC_OFF], Frame(10, 10))
        reader.names = False
        reading = reader.read()
        self.assertEqual((reading.state, reading.meeting, reading.browser, reading.mute),
                         ("present", True, "chrome", callmute.MUTED))
        reader._capture.assert_not_called()

    def test_a_page_in_another_language_is_read_by_its_look_with_one_capture(self):
        frame = Frame(1200, 700)
        call_bar(frame, muted=True)
        frame.outline(10, 20, 300, 185, 4)
        # made-up words no table knows; the label of who speaks inside the azure border
        elements = [Element(BUTTON, "Zorvat"), Element(BUTTON, "Mikro plen"),
                    Element(TEXT, "Ada Example", "", (122, 200, 210, 220))]
        reader = meet_reader(elements, frame)
        reading = reader.read()
        self.assertEqual((reading.state, reading.mute, reading.active), ("ready", callmute.MUTED, ("Ada Example",)))
        self.assertEqual(reader._capture.call_count, 2)
        reader.names = False
        reading = reader.read()
        self.assertEqual((reading.state, reading.mute), ("present", callmute.MUTED))

    def test_a_page_in_another_language_without_the_pill_is_no_meeting(self):
        reader = meet_reader([Element(BUTTON, "Zorvat"), Element(TEXT, "Ada Example", "", (122, 200, 210, 220))],
                             Frame(1200, 700))
        self.assertEqual(reader.read().state, "no-meeting")
        self.assertIsNotNone(reader._window)                     # its gate is kept for the next picture

    def test_a_minimised_page_in_another_language_is_not_captured(self):
        reader = meet_reader([Element(BUTTON, "Zorvat")], Frame(1200, 700))
        reader._user32.IsIconic.return_value = True
        self.assertEqual(reader.read().state, "no-meeting")
        reader._capture.assert_not_called()


class RecorderTest(unittest.TestCase):
    def recorder(self):
        from test_recorder import gstreamer

        from scriba.app import recording
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        plan = devices.Plan(None, (devices.Device("out", "Headset", devices.OUTPUT),))
        made = gstreamer().Recorder(plan, folder, "invented")
        made._state, made.call_stop_minutes, made.follow_call = "recording", 5, True
        made._takes["me-1"] = recording.Take("me-1", "me", "Headset", folder / "invented_microfono.flac")
        self.at = 0.0
        made.elapsed = lambda: self.at
        return made

    def test_the_meet_call_starts_and_ends_with_the_browsers_microphone(self):
        from scriba.app.teams import Reading
        made = self.recorder()
        in_call = devices.Device("headset-mic", "Headset", devices.INPUT, programs=(CHROME,))
        released = devices.Device("headset-mic", "Headset", devices.INPUT)
        made._last_output_sample = made._last_output_sound = 1.0
        self.assertFalse(made._check_call([in_call], 1.0))
        self.assertIsNone(made._call_end.began)              # a browser alone is no call: it may be a video
        self.at = 2.0
        made.teams_reading(Reading("ready", people=2, title="", browser="chrome"))
        self.assertEqual((made._call_end.began, made._call_browsers), (2.0, {"chrome"}))
        for self.at in (10.0, 20.0):
            made._last_output_sample = made._last_output_sound = self.at
            made._check_call([in_call], self.at)
        self.assertIsNone(made._call_end.ended)
        self.at = 21.0                                       # the user leaves: no leave button, no microphone
        made.teams_reading(Reading("no-meeting"))
        made._last_output_sample = 23.0
        self.assertFalse(made._check_call([released], 23.0))
        self.assertEqual(made._call_end.ended, 20.0)                # the last sound heard
        self.assertTrue(made._call_end.prompt)

    def test_a_meet_tab_out_of_sight_in_a_silent_stretch_is_no_end_while_the_browser_keeps_the_microphone(self):
        # the second review: another tab, six readings without the window
        # (teams.follow gives "ended"), a minute and more with nothing played
        from scriba.app.teams import Reading
        made = self.recorder()
        in_call = devices.Device("headset-mic", "Headset", devices.INPUT, programs=(CHROME,))
        released = devices.Device("headset-mic", "Headset", devices.INPUT)
        self.at = 2.0
        made.teams_reading(Reading("ready", people=2, title="", browser="chrome"))
        made._last_output_sample = made._last_output_sound = 10.0
        made._check_call([in_call], 10.0)
        self.at = 11.0
        made.teams_reading(Reading("ended"))                 # the tab out of sight, as follow() says it
        for self.at in (40.0, 80.0, 200.0):                  # silence out: nobody speaks, the call is open
            made._last_output_sample = self.at
            self.assertFalse(made._check_call([in_call], self.at))
        self.assertIsNone(made._call_end.ended)
        self.at = 201.0                                      # hung up: the browser leaves the microphone
        made._last_output_sample = self.at
        made._check_call([released], self.at)
        self.at = 203.5
        made._last_output_sample = self.at
        made._check_call([released], self.at)
        self.assertIsNotNone(made._call_end.ended)           # within seconds of the microphone left

    def test_the_headset_taken_by_the_meet_call_is_followed_with_its_tab_out_of_sight(self):
        # the fourth review: built-in microphone to headset while the Meet
        # tab was behind another; followed only on coming back to the tab
        from unittest import mock

        from scriba.app.teams import Reading
        made = self.recorder()
        builtin = devices.Device("builtin-mic", "Microphone", devices.INPUT, programs=(CHROME,))
        headset = devices.Device("headset-mic", "Headset", devices.INPUT, programs=(CHROME,))
        builtin_left = devices.Device("builtin-mic", "Microphone", devices.INPUT)
        self.at = 2.0
        made.teams_reading(Reading("ready", people=2, title="", browser="chrome"))
        made._check_call([builtin], 2.0)
        self.at = 10.0
        made.teams_reading(Reading("no-meeting"))            # another tab in front
        self.assertTrue(made._call_end.blocks_follow)
        made._branches["me-1"] = mock.Mock()
        added = []
        made._add_live = lambda device, role, at, kind, detail="": added.append(device) or True
        for self.at in range(20, 20 + devices.FOLLOW_AFTER):
            made._follow_the_call("me-1", builtin, [builtin_left, headset], float(self.at))
        self.assertEqual([d.id for d in added], ["headset-mic"])
        self.assertTrue(made._takes["me-1"].replaced)

    def test_with_its_tab_out_of_sight_only_the_call_browser_s_microphone_is_followed(self):
        from unittest import mock

        from scriba.app.teams import Reading
        made = self.recorder()
        # the microphone recorded no longer held by the call: only the filter
        # keeps Teams' microphone from being followed
        builtin = devices.Device("builtin-mic", "Microphone", devices.INPUT)
        other = devices.Device("usb-mic", "USB", devices.INPUT, programs=(r"C:\Teams\ms-teams.exe",))
        self.at = 2.0
        made.teams_reading(Reading("ready", people=2, title="", browser="chrome"))
        made.teams_reading(Reading("no-meeting"))
        made._branches["me-1"] = mock.Mock()
        added = []
        made._add_live = lambda device, role, at, kind, detail="": added.append(device) or True
        for self.at in range(20, 20 + devices.FOLLOW_AFTER):
            made._follow_the_call("me-1", builtin, [builtin, other], float(self.at))
        self.assertEqual(added, [])                           # Teams is not the call shown last

    def test_with_its_tab_out_of_sight_the_browser_of_the_last_call_is_the_one_followed(self):
        # the fifth review: a call in Chrome, then one in Edge, Edge's tab
        # hidden: a microphone Chrome alone opened was followed
        from unittest import mock

        from scriba.app.teams import Reading
        made = self.recorder()
        edge = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"
        builtin = devices.Device("builtin-mic", "Microphone", devices.INPUT)
        by_chrome = devices.Device("usb-mic", "USB", devices.INPUT, programs=(CHROME,))
        by_edge = devices.Device("headset-mic", "Headset", devices.INPUT, programs=(edge,))
        self.at = 2.0
        made.teams_reading(Reading("ready", people=2, title="", browser="chrome"))
        made.teams_reading(Reading("ready", people=2, title="", browser="msedge"))
        made.teams_reading(Reading("no-meeting"))             # Edge's tab hidden
        made._branches["me-1"] = mock.Mock()
        added = []
        made._add_live = lambda device, role, at, kind, detail="": added.append(device) or True
        for self.at in range(20, 20 + devices.FOLLOW_AFTER):
            made._follow_the_call("me-1", builtin, [builtin, by_chrome], float(self.at))
        self.assertEqual(added, [])                           # Chrome's call is not the last one
        for self.at in range(30, 30 + devices.FOLLOW_AFTER):
            made._follow_the_call("me-1", builtin, [builtin, by_chrome, by_edge], float(self.at))
        self.assertEqual([d.id for d in added], ["headset-mic"])

    def test_meets_mute_marks_the_microphone_alongside_the_indicator(self):
        from scriba.app.teams import Reading
        made = self.recorder()
        for self.at, reading in ((5.0, Reading("ready", browser="chrome", mute=callmute.MUTED)),
                                 (6.0, None),
                                 (9.0, Reading("ready", browser="chrome", mute=callmute.UNMUTED)),
                                 (12.0, Reading("unavailable", browser="chrome", mute=callmute.MUTED)),
                                 (13.0, Reading("unavailable")),
                                 (15.0, Reading("no-meeting"))):
            if reading is None:
                made.call_state(callmute.UNKNOWN)            # the indicator, not found for a browser
            else:
                made.teams_reading(reading)
        self.assertEqual(made._takes["me-1"].muted, ((5.0, 9.0), (12.0, None)))   # no call shown is no end
        self.at = 16.0
        made._check_call([devices.Device("headset-mic", "Headset", devices.INPUT)], self.at)
        self.assertEqual(made._takes["me-1"].muted, ((5.0, 9.0), (12.0, 16.0)))   # the browser left the microphone

    def test_a_mute_held_while_another_tab_is_shown_ends_only_with_the_call(self):
        # the review's sequence: muted in Meet at 5 s, another tab at 10 s
        from scriba.app.teams import Reading
        made = self.recorder()
        in_call = devices.Device("headset-mic", "Headset", devices.INPUT, programs=(CHROME,))
        released = devices.Device("headset-mic", "Headset", devices.INPUT)
        made._last_output_sample = made._last_output_sound = 1.0
        self.at = 5.0
        made.teams_reading(Reading("ready", people=2, browser="chrome", mute=callmute.MUTED))
        self.at = 10.0
        made.teams_reading(Reading("no-meeting"))            # the Meet tab is not the one shown
        for self.at in (12.0, 30.0):                         # the call goes on: the browser keeps the microphone
            made._last_output_sample = made._last_output_sound = self.at
            made._check_call([in_call], self.at)
            made.teams_reading(Reading("no-meeting"))
        self.assertEqual(made._takes["me-1"].muted, ((5.0, None),))
        self.at = 40.0                                       # hung up: the browser leaves the microphone
        made._check_call([released], self.at)
        self.assertEqual(made._takes["me-1"].muted, ((5.0, 40.0),))

    def test_a_held_mute_ends_when_the_window_shows_the_microphone_on_again(self):
        from scriba.app.teams import Reading
        made = self.recorder()
        for self.at, reading in ((5.0, Reading("ready", browser="chrome", mute=callmute.MUTED)),
                                 (10.0, Reading("no-meeting")),
                                 (20.0, Reading("ready", browser="chrome", mute=callmute.UNMUTED))):
            made.teams_reading(reading)
        self.assertEqual(made._takes["me-1"].muted, ((5.0, 20.0),))

    def test_meets_mute_is_left_alone_when_the_preference_is_off(self):
        from scriba.app.teams import Reading
        made = self.recorder()
        made.follow_call = False
        made.teams_reading(Reading("ready", browser="chrome", mute=callmute.MUTED))
        self.assertEqual(made._takes["me-1"].muted, ())


class CallEndTest(unittest.TestCase):
    def test_a_tab_switched_away_ends_nothing_while_the_call_plays(self):
        end = callend.CallEnd()
        end.teams("ready", 0)
        end.teams("no-meeting", 30)                          # the Meet tab is no longer the active one
        end.update(31, True, 30.5, True)                     # the browser keeps the microphone, voices play
        end.update(40, True, 39.5, True)
        self.assertIsNone(end.ended)
        end.teams("ready", 45)                               # back to the tab
        self.assertFalse(end.blocks_follow)


if __name__ == "__main__":
    unittest.main()
