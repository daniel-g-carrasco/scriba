"""Teams' call window read by its AutomationIds, the same in every language,
with words in reserve. The elements are invented with the structure
measured on 2026-12-06 in Italian and in English (no real name in them)."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

import _setup  # noqa: F401
from scriba.core import callmute, devices, teams
from scriba.core.teams import GROUP, IMAGE, MENU_ITEM, Element

BUTTON, TEXT, TOOLBAR = 50000, 50020, 50021
TEAMS = r"C:\Program Files\WindowsApps\MSTeams_invented\ms-teams.exe"
PERSON_ID = "8:orgid:00000000-0000-0000-0000-00000000000{}"

# the words of the call bar in each language: Italian and English as
# measured, then a language nobody knows (Scriba has none of its words)
LANGUAGES = {
    "it": {"leave": "Abbandona", "clock": "Tempo trascorso 00:42", "bar": "Controlli riunione",
           "off": "Riattiva microfono", "on": "Disattiva microfono", "people": "Partecipanti",
           "role": "Organizzatore", "muted": "Disattivato", "title": "Riunione con {}"},
    "en": {"leave": "Leave", "clock": "Elapsed time 00:21", "bar": "Meeting controls",
           "off": "Unmute mic", "on": "Mute mic", "people": "People",
           "role": "Organizer", "muted": "Muted", "title": "Meeting with {}"},
    "xx": {"leave": "Vorlak", "clock": "Zentra 00:13", "bar": "Kolvi zentra",
           "off": "Brisk mivo", "on": "Drask mivo", "people": "Pelvo",
           "role": "Ordak", "muted": "Mivo drask", "title": "Zuvel ka {}"},
}


def call_bar(words, *, mic="off", leave=True):
    bar = [Element("indicators", TOOLBAR), Element("call-duration-custom", TEXT, words["clock"]),
           Element("horizontalMiddleEnd", TOOLBAR, words["bar"]),
           Element("microphone-button", BUTTON, words[mic], (1483, 108, 1577, 195)),
           Element("roster-button", BUTTON, words["people"])]
    return bar + ([Element("hangup-button", BUTTON, words["leave"])] if leave else [])


def roster(words, *names):
    items = [Element("roster-participants-search-input", 50004)]
    for n, name in enumerate(names):
        person = PERSON_ID.format(n)
        items += [Element(teams.ROSTER_ITEM + person, GROUP, f"{name}, {words['role']}, {words['muted']}",
                          (2654, 553 + 90 * n, 3223, 640 + 90 * n)),
                  Element(teams.ROSTER_MIC + person, IMAGE, words["muted"], (3154, 578 + 90 * n, 3190, 615 + 90 * n))]
    return items


def tile(label, n=0):
    return Element("", MENU_ITEM, label, (100 + 400 * n, 300, 480 + 400 * n, 520))


class InCallTest(unittest.TestCase):
    def test_the_leave_button_tells_the_call_in_every_language(self):
        for language, words in LANGUAGES.items():
            with self.subTest(language=language):
                self.assertTrue(teams.window(call_bar(words)).in_call)

    def test_the_clock_and_the_microphone_together_tell_it_without_the_leave_button(self):
        words = LANGUAGES["xx"]
        self.assertTrue(teams.window(call_bar(words, leave=False)).in_call)
        alone = [e for e in call_bar(words, leave=False) if e.automation_id != "call-duration-custom"]
        self.assertFalse(teams.window(alone).in_call)

    def test_the_main_window_and_the_join_screen_are_no_call(self):
        main = [Element("more-options-header", BUTTON, "Zentra"), Element("ms-searchux-input", 50003, "Vorlak")]
        join = main + [Element("prejoin-join-button", BUTTON, "Vorlak ka")]
        self.assertFalse(teams.window(main).in_call)
        self.assertFalse(teams.window(join).in_call)


class MuteTest(unittest.TestCase):
    def test_the_microphone_button_says_the_mute_in_italian_and_english(self):
        for language in ("it", "en"):
            words = LANGUAGES[language]
            with self.subTest(language=language):
                self.assertEqual(teams.window(call_bar(words, mic="off")).mute, callmute.MUTED)
                self.assertEqual(teams.window(call_bar(words, mic="on")).mute, callmute.UNMUTED)

    def test_mute_mic_is_not_read_inside_unmute_mic(self):
        self.assertEqual(teams.microphone_mute("Unmute mic"), callmute.MUTED)
        self.assertEqual(teams.microphone_mute("  mute   MIC "), callmute.UNMUTED)

    def test_an_unknown_name_says_nothing_and_the_call_is_still_told(self):
        window = teams.window(call_bar(LANGUAGES["xx"], mic="off"))
        self.assertTrue(window.in_call)
        self.assertEqual(window.mute, callmute.UNKNOWN)

    def test_the_reader_gives_the_mute_without_names(self):
        from scriba.app import teams as reader_module
        reader = reader_module.Reader.__new__(reader_module.Reader)
        reader.names = False
        reader._user32 = Mock()
        reader._call_windows = lambda: [(123, "")]
        reader._elements = lambda _hwnd: teams.window(call_bar(LANGUAGES["en"], mic="off"))
        reading = reader.read()
        self.assertEqual((reading.state, reading.meeting, reading.mute), ("present", True, callmute.MUTED))


class RosterTest(unittest.TestCase):
    def test_the_panel_names_people_in_every_language_by_position(self):
        for language, words in LANGUAGES.items():
            with self.subTest(language=language):
                window = teams.window(call_bar(words) + roster(words, "Anna Rossi", "Bruno Verdi - Studio Finto"))
                self.assertEqual(window.roster, ("Anna Rossi", "Bruno Verdi - Studio Finto"))
                self.assertEqual(window.people, 2)

    def test_a_name_with_a_comma_is_kept_whole_where_a_tile_has_it(self):
        words = LANGUAGES["it"]
        elements = (call_bar(words) + roster(words, "Rossi, Anna", "Bruno Verdi")
                    + [tile("Rossi, Anna, Microfono disattivato"), tile("Bruno Verdi, video acceso", 1)])
        window = teams.window(elements)
        self.assertEqual(window.roster, ("Rossi, Anna", "Bruno Verdi"))
        self.assertEqual(teams.roster_name("Rossi, Anna, Ordak, Mivo drask", "Mivo drask"), "Rossi")
        self.assertEqual(teams.roster_name("Rossi, Anna, Ordak, Mivo drask", "Mivo drask", ("Rossi, Anna",)),
                         "Rossi, Anna")
        self.assertEqual(teams.roster_name("Anna Rossi, Mivo drask", "Mivo drask"), "Anna Rossi")

    def test_in_an_unknown_language_the_panel_finds_the_tiles(self):
        words = LANGUAGES["xx"]
        elements = (call_bar(words) + roster(words, "Anna Rossi", "Carla Neri")
                    + [tile("Anna Rossi, Mivo drask, Zentra ka", 0), tile("Vlek mivo, Carla Neri, Mivo drask", 1),
                       tile("Anna, Mivo drask", 2)])
        window = teams.window(elements)
        self.assertEqual([person.name for person, _rect in window.tiles], ["Anna Rossi"])
        # the user's own tile has no word Scriba knows: the panel counts, names nobody
        self.assertEqual(window.people, 2)
        self.assertEqual(window.remote_names, ("Anna Rossi",))

    def test_the_user_is_told_apart_in_the_panel_by_the_own_tile(self):
        words = LANGUAGES["it"]
        elements = (call_bar(words) + roster(words, "Carla Neri", "Anna Rossi")
                    + [tile("Video personale, Carla Neri, Microfono disattivato")])
        window = teams.window(elements)
        self.assertEqual(window.own, ("Carla Neri",))
        self.assertEqual(window.remote_names, ("Anna Rossi",))
        self.assertEqual(window.people, 2)
        self.assertEqual(set(window.names), {"Carla Neri", "Anna Rossi"})

    def test_without_the_own_tile_the_panel_counts_and_names_nobody(self):
        words = LANGUAGES["en"]
        window = teams.window(call_bar(words) + roster(words, "Carla Neri", "Anna Rossi"))
        self.assertEqual((window.people, window.remote_names), (2, ()))
        self.assertEqual(window.names, ("Carla Neri", "Anna Rossi"))

    def test_the_panels_microphone_image_is_no_tile(self):
        words = LANGUAGES["en"]
        window = teams.window(call_bar(words) + roster(words, "Anna Rossi"))
        self.assertEqual(window.tiles, ())


class TitleTest(unittest.TestCase):
    def test_the_window_title_loses_the_programs_name(self):
        self.assertEqual(teams.window_title("Piano lavori | Microsoft Teams"), "Piano lavori")
        self.assertEqual(teams.window_title("Microsoft Teams"), "")
        self.assertEqual(teams.window_title("Riunione | Microsoft Teams"), "")

    def test_the_default_name_is_known_by_its_words(self):
        for language in ("it", "en"):
            title = LANGUAGES[language]["title"].format("Anna Rossi - Studio Finto")
            with self.subTest(language=language):
                self.assertTrue(teams.default_title(title))

    def test_in_an_unknown_language_by_a_name_read_in_the_call(self):
        title = LANGUAGES["xx"]["title"].format("Anna Rossi")
        self.assertFalse(teams.default_title(title))
        self.assertTrue(teams.default_title(title, ("Anna Rossi",)))
        self.assertFalse(teams.default_title("Revisione del progetto esecutivo con Anna Rossi", ("Anna Rossi",)))
        self.assertFalse(teams.default_title("Anna Rossi", ("Anna Rossi",)))       # a call's: "Call with"
        self.assertFalse(teams.default_title("Piano lavori", ("Anna Rossi",)))

    def test_the_recorder_proposes_no_default_name_and_keeps_a_real_title(self):
        from test_recorder import gstreamer
        from scriba.app.teams import Reading
        words = LANGUAGES["xx"]
        with tempfile.TemporaryDirectory() as folder:
            plan = devices.Plan(None, (devices.Device("out", "Headset", devices.OUTPUT),))
            recorder = gstreamer().Recorder(plan, Path(folder), "invented")
            recorder._state, recorder.teams_names = "recording", True
            # the first reading has the title before anybody is read
            recorder.teams_reading(Reading("unavailable", people=1, title=words["title"].format("Carla Neri")))
            recorder.teams_reading(Reading("unavailable", people=3, names=("Carla Neri", "Anna Rossi", "Bruno Verdi")))
            self.assertEqual(recorder._teams_metadata(), ("", ""))
            recorder.teams_reading(Reading("ready", people=3, title="Piano lavori"))
            self.assertEqual(recorder._teams_metadata(), ("Piano lavori", ""))


class UnrecognisedTest(unittest.TestCase):
    """A Teams whose controls changed their ids (an update) reads as "no
    call" with no error: it is told apart by the microphone Teams holds."""

    def test_teams_holding_a_microphone_with_no_call_in_its_window_is_found_once(self):
        seen = teams.Unrecognised()
        found = [seen.look(at, "no-meeting", False, True, at - 1.0) for at in range(0, 200, 2)]
        self.assertEqual(found.count(True), 1)
        self.assertEqual(found.index(True) * 2, teams.UNRECOGNISED_AFTER)
        self.assertTrue(seen.found)
        self.assertFalse(seen.look(200, "no-meeting", False, False, 199.0))     # the call is over
        self.assertFalse(seen.found)

    def test_a_ringing_call_a_silent_wait_and_a_window_not_read_are_not_it(self):
        seen = teams.Unrecognised()
        self.assertFalse(any(seen.look(at, "no-meeting", False, True, at) for at in range(0, 50, 2)))
        seen.look(50, "no-meeting", False, False, 50.0)                     # the microphone released: it starts over
        self.assertFalse(any(seen.look(at, "no-meeting", False, True, at) for at in range(52, 100, 2)))
        self.assertFalse(any(seen.look(at, state, False, True, at) for at in range(100, 300, 2)
                             for state in ("unavailable", "error", "")))
        waiting = teams.Unrecognised()                                      # before joining: nothing is played
        self.assertFalse(any(waiting.look(at, "no-meeting", False, True, sound) for at in range(10, 300, 2)
                             for sound in (None, 5.0)))

    def test_a_call_read_once_proves_the_controls(self):
        seen = teams.Unrecognised()
        seen.look(0, "ready", True, True, 0.0)
        # Teams keeps a microphone after the call: not a call that is not recognised
        self.assertFalse(any(seen.look(at, "no-meeting", False, True, at) for at in range(2, 300, 2)))

    def test_the_recorder_says_it_once_and_the_page_shows_it_while_it_lasts(self):
        from test_recorder import gstreamer
        from scriba.app import recording
        from scriba.app.teams import Reading
        in_call = devices.Device("mic", "Headset", devices.INPUT, programs=(TEAMS,))
        with tempfile.TemporaryDirectory() as folder:
            plan = devices.Plan(None, (devices.Device("out", "Headset", devices.OUTPUT),))
            recorder = gstreamer().Recorder(plan, Path(folder), "invented")
            recorder._state, recorder.teams_names = "recording", True
            recorder.teams_reading(Reading("no-meeting"))
            with unittest.mock.patch("scriba.app.recorder.note") as noted:
                for at in range(0, 121, 2):
                    recorder._last_output_sound = float(at)                 # the others are heard
                    recorder._check_call([in_call], float(at))
            self.assertEqual([(e.kind, e.at) for e in recorder.snapshot().events],
                             [(recording.CALL_UNRECOGNISED, float(teams.UNRECOGNISED_AFTER))])
            noted.assert_called_once()
            self.assertEqual(recorder.snapshot().teams_state, recording.CALL_UNRECOGNISED)
            recorder._check_call([devices.Device("mic", "Headset", devices.INPUT)], 122.0)
            self.assertEqual(recorder.snapshot().teams_state, "no-meeting")

    def test_the_recorder_says_which_watch_did_not_open(self):
        # 11/12/2026 and 18/12/2026: UI Automation refused one of the two watches, and nothing told the user
        from test_recorder import gstreamer
        from scriba.app import recording

        def refused():
            raise OSError("CreatePropertyCondition: 0x80004005")
        with tempfile.TemporaryDirectory() as folder:
            plan = devices.Plan(None, (devices.Device("out", "Headset", devices.OUTPUT),))
            recorder = gstreamer().Recorder(plan, Path(folder), "invented")
            recorder._state, recorder.teams_names = "recording", True
            recorder.call_indicator = recorder.teams_reader = refused
            with unittest.mock.patch("scriba.app.callmute.complain"):
                recorder._watch_call()
                recorder._watch_teams()
            status = recorder.snapshot()
            self.assertEqual([e.kind for e in status.events], [recording.NO_MUTE_INDICATOR, recording.NO_CALL_WINDOW])
            self.assertEqual(status.teams_state, "error")


class ReaderTest(unittest.TestCase):
    def test_a_call_in_an_unknown_language_reads_people_from_the_panel(self):
        from scriba.app import teams as reader_module
        words = LANGUAGES["xx"]
        elements = (call_bar(words, mic="on") + roster(words, "Anna Rossi", "Carla Neri")
                    + [tile("Anna Rossi, Mivo drask, Zentra ka")])
        reader = reader_module.Reader.__new__(reader_module.Reader)
        reader.names = True
        reader._user32 = Mock()
        reader._user32.IsIconic.return_value = True
        reader._call_windows = lambda: [(123, "")]
        reader._elements = lambda _hwnd: teams.window(elements)
        reader._window_text = lambda _hwnd: words["title"].format("Carla Neri") + " | Microsoft Teams"
        reader._window, reader._policy = None, reader_module.CapturePolicy()
        reading = reader.read()
        self.assertEqual(reading.state, "minimized")
        self.assertEqual((reading.people, reading.remote_names), (2, ("Anna Rossi",)))
        self.assertEqual(reading.title, "Zuvel ka Carla Neri")
        self.assertEqual(reading.mute, callmute.UNKNOWN)
        self.assertTrue(teams.default_title(reading.title, reading.names))


if __name__ == "__main__":
    unittest.main()
