"""Catalogue messages whose source is the speech language table."""

from runpy import run_path


def messages(root):
    source = root / "src/scriba/core/speech_languages.py"
    if not source.is_file():
        return set()
    languages = run_path(str(source))["LANGUAGES"]
    return {(None, name) for name, _ in languages.values()}
