"""The interface catalogues Scriba ships, independent of the spoken language."""

from scriba.i18n import _, translation_for

# The source strings are English. Add each reviewed catalogue with its autonym.
LANGUAGES = {
    "en": "English",
    "it": "Italiano",
    "es": "Español",
    "pt": "Português",
    "fr": "Français",
    "de": "Deutsch",
}


CATALOGUES = tuple(code for code in LANGUAGES if code != "en")


def translations(message: str) -> set[str]:
    """Recognise labels saved by any installed interface catalogue."""
    return {translation_for(code).gettext(message) for code in LANGUAGES} | {_(message)}
