"""One time estimate for closing, joining, cleaning and mixing."""

from __future__ import annotations

import math
import threading
import time
from dataclasses import dataclass
from time import time as wall_time

from scriba.core.trim_range import valid_interval
from scriba.app import jobs

RATES = {"joining": 180.0, "cleaning": 12.0, "mixing": 50.0}
CHOICE_SECONDS = 120


@dataclass(frozen=True)
class CutProposal:
    interval: tuple[float, float]
    duration: float
    call: tuple[float, float] | None
    deadline: float
    answer: tuple[float, float] | None = None

    @classmethod
    def create(cls, interval, duration, call):
        return cls(interval, duration, call, wall_time() + CHOICE_SECONDS)

    @classmethod
    def load(cls, data):
        if data is None:
            return None
        interval = tuple(data["interval"])
        duration, deadline = float(data["duration"]), float(data["deadline"])
        call = tuple(data["call"]) if data.get("call") else None
        answer = tuple(data["answer"]) if data.get("answer") else None
        if not math.isfinite(deadline) or any(
                not valid_interval(start, end, duration) for start, end in (interval, call or interval, answer or interval)):
            raise ValueError("invalid recording trim proposal")
        return cls(interval, duration, call, deadline, answer)

    def left(self):
        return max(0, math.ceil(self.deadline - wall_time()))

    def selection(self):
        return self.answer if self.answer is not None else self.interval if not self.left() else None

    def accepts(self, interval):
        start, end = interval
        return self.answer is None and self.left() > 0 and valid_interval(start, end, self.duration)


@dataclass(frozen=True)
class Progress:
    step: str
    fraction: float
    remaining: float
    slow: bool


class Estimate:
    def __init__(self, speed_file, duration, tracks, microphones, *, timer=time.monotonic):
        self._timer, self._file = timer, speed_file
        self._lock = threading.Lock()
        self._name, self._start, self._fraction = "closing", timer(), 0.0
        self._displayed = 0.0
        self._measured = {}
        outputs = tracks - microphones
        duration = max(1.0, duration)
        self._units = {"joining": duration * tracks,
                       "cleaning": duration * (microphones * (outputs + 1) if outputs else 0),
                       "mixing": duration * (tracks + 1)}
        saved = jobs.load_speeds(speed_file)
        self._cost = {"closing": 2.0}
        for key, rate in RATES.items():
            if key == "cleaning":
                self._cost.update(waiting=0.0, trimming=0.0)
            observed = saved.get(f"recording:{key}", rate)
            self._cost[key] = self._units[key] / (observed if math.isfinite(observed) else rate)
        self._duration = duration

    def use_excerpt(self, duration):
        with self._lock:
            duration = max(1.0, duration)
            ratio = duration / self._duration
            for step in ("cleaning", "mixing"):
                self._cost[step] *= ratio
                self._units[step] *= ratio
            self._duration = duration

    def _remember(self, now):
        spent = now - self._start
        units = self._units.get(self._name, 0)
        if spent >= .25 and units:
            self._measured[f"recording:{self._name}"] = units / spent

    def step(self, name):
        with self._lock:
            if name != self._name:
                if name == "trimming":
                    self._cost[name] = self._cost["joining"] / 4
                now = self._timer()
                self._remember(now)
                self._name, self._start, self._fraction = name, now, 0.0

    def report(self, fraction):
        with self._lock:
            self._fraction = max(self._fraction, min(1.0, fraction))

    def complete(self):
        with self._lock:
            self._remember(self._timer())
            self._name, self._displayed = "", 1.0
        try:
            jobs.remember_speeds(self._file, self._measured)
        except OSError:
            pass  # the time estimate is a cache

    def snapshot(self):
        with self._lock:
            if not self._name:
                return Progress("", 1.0, 0.0, False)
            steps = list(self._cost)
            index = steps.index(self._name)
            earlier = sum(self._cost[name] for name in steps[:index])
            later = sum(self._cost[name] for name in steps[index + 1:])
            cost = self._cost[self._name]
            fraction = self._fraction
            spent = max(0.0, self._timer() - self._start)
            slow = spent > max(2.0, 2 * cost)
            remaining = (max(cost * .25, spent / fraction) * (1 - fraction)
                         if .03 <= fraction < 1 else max(0.0, cost - spent))
            if slow and fraction < .03:
                remaining = max(cost, spent / 2)
            total = earlier + cost + later
            self._displayed = max(self._displayed, min(.99, (earlier + cost * fraction) / total))
            return Progress(self._name, self._displayed, remaining + later, slow)
