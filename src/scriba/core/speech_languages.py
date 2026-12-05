"""Explicit Whisper choices, based on the large-v3 language benchmarks."""

# Common Voice 15 or FLEURS: large-v3 at most 20% WER (CER where marked).
# https://github.com/openai/whisper#available-models-and-languages
# Whisper code: (English label, three-letter media language tag).
LANGUAGES = {
    "auto": ("Automatic", "und"),
    "it": ("Italian", "ita"),
    "en": ("English", "eng"),
    "ar": ("Arabic", "ara"),
    "az": ("Azerbaijani", "aze"),
    "bs": ("Bosnian", "bos"),
    "bg": ("Bulgarian", "bul"),
    "yue": ("Cantonese", "yue"),
    "ca": ("Catalan", "cat"),
    "zh": ("Chinese (Mandarin)", "zho"),
    "hr": ("Croatian", "hrv"),
    "cs": ("Czech", "ces"),
    "da": ("Danish", "dan"),
    "nl": ("Dutch", "nld"),
    "et": ("Estonian", "est"),
    "fi": ("Finnish", "fin"),
    "fr": ("French", "fra"),
    "gl": ("Galician", "glg"),
    "de": ("German", "deu"),
    "el": ("Greek", "ell"),
    "hi": ("Hindi", "hin"),
    "hu": ("Hungarian", "hun"),
    "id": ("Indonesian", "ind"),
    "ja": ("Japanese", "jpn"),
    "ko": ("Korean", "kor"),
    "lv": ("Latvian", "lav"),
    "mk": ("Macedonian", "mkd"),
    "ms": ("Malay", "msa"),
    "no": ("Norwegian", "nor"),
    "pl": ("Polish", "pol"),
    "pt": ("Portuguese", "por"),
    "ro": ("Romanian", "ron"),
    "ru": ("Russian", "rus"),
    "sr": ("Serbian", "srp"),
    "sk": ("Slovak", "slk"),
    "sl": ("Slovenian", "slv"),
    "es": ("Spanish", "spa"),
    "sv": ("Swedish", "swe"),
    "tl": ("Tagalog", "tgl"),
    "ta": ("Tamil", "tam"),
    "th": ("Thai", "tha"),
    "tr": ("Turkish", "tur"),
    "uk": ("Ukrainian", "ukr"),
    "vi": ("Vietnamese", "vie"),
}
DEFAULT = "it"


def media_code(language: str) -> str:
    """The language of a video subtitle track, or undetermined."""
    return LANGUAGES.get(language, LANGUAGES["auto"])[1]
