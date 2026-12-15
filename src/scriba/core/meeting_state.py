"""The visible states and available actions of a meeting."""

from enum import Enum


class State(Enum):
    RECORDING = ("recording", True, "record")
    FINISHING = ("finishing", True, "record")
    REFINING = ("refining", True, "postpone")
    FINISH_QUEUED = ("finish_queued", True, "postpone")
    CHOICE = ("choice", True, "choose")
    TRANSCRIPTION_QUEUED = ("transcription_queued", True, "discard")
    TRANSCRIBING = ("transcribing", True, "discard")
    TRANSCRIPTION_FAILED = ("transcription_failed", True, "retry_transcription")
    RECOVER = ("recover", True, "recover")
    UNAVAILABLE = ("unavailable", True, None)
    READY = ("ready", False, "transcribe")
    TRANSCRIBED = ("transcribed", False, "transcript")

    def __new__(cls, value, counts, action):
        state = object.__new__(cls)
        state._value_ = value
        state.counts = counts
        state.action = action
        return state


def describe(*, recording=False, finishing=False, choice=False, refining=False, finish_queued=False,
             recoverable=False, unavailable=False, transcribed=False, transcription_queued=False,
             transcribing=False, transcription_failed=False):
    if finishing:
        return State.FINISHING
    if recording:
        return State.RECORDING
    if refining:
        return State.REFINING
    if finish_queued:
        return State.FINISH_QUEUED
    if unavailable:
        return State.UNAVAILABLE
    if choice:
        return State.CHOICE
    if recoverable:
        return State.RECOVER
    if transcribing:
        return State.TRANSCRIBING
    if transcription_failed:
        return State.TRANSCRIPTION_FAILED
    if transcription_queued:
        return State.TRANSCRIPTION_QUEUED
    return State.TRANSCRIBED if transcribed else State.READY
