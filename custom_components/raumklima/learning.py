"""How long airing has to last, learned per room from the history (humidity and window contacts, LEARN_DAYS days).

What counts is what remains one hour after closing; the short drop while airing comes back quickly from furniture and
walls. Model: lasting drop = max_drop · (1 - e^(-minutes/tau)), least squares over a fixed list of tau. Times are Unix
milliseconds. Pure functions, no Home Assistant imports.

Ported from the home app (AiringLearning, ClimateHistory.Series/OpenIntervals, 2026-12-07) - same results.
"""

from __future__ import annotations

import math
from collections.abc import Iterable
from dataclasses import dataclass

LEARN_DAYS = 30
MIN_EVENTS = 3
MAX_EVENT_MINUTES = 240
MIN_RECOMMENDED = 5
MAX_RECOMMENDED = 30
# Target: enough drop that humidity stays below this (lower in the cold, see rules.evaluate).
TARGET_HUMIDITY = 60.0 - 3
# Never aim lower than this - it gets too dry.
MIN_TARGET_HUMIDITY = 40.0
TAUS = [2, 3, 4, 5, 7, 10, 15, 20, 30, 45, 60, 90, 120]
HOUR = 3_600_000
MAX_POINTS = 1500


@dataclass(frozen=True)
class AiringEvent:
    start: int
    minutes: float
    before: float
    after: float


@dataclass(frozen=True)
class AiringModel:
    tau: float
    max_drop: float
    count: int

    def drop(self, minutes: float) -> float:
        return self.max_drop * (1 - math.exp(-minutes / self.tau))


def _value_at(series: list[tuple[int, float]], t: int) -> float | None:
    value = None
    for at, v in series:
        if at > t:
            break
        value = v
    return value


def events(humidity: list[tuple[int, float]], open_intervals: list[tuple[int, int]], now: int) -> list[AiringEvent]:
    """Airings with a value before and one hour after. Not counted: still open, longer than MAX_EVENT_MINUTES, less than
    an hour ago, or aired again within the hour after."""
    result = []
    for i, (start, end) in enumerate(open_intervals):
        minutes = (end - start) / 60_000
        next_start = open_intervals[i + 1][0] if i + 1 < len(open_intervals) else math.inf
        if end >= now or end + HOUR > now or next_start <= end + HOUR or minutes > MAX_EVENT_MINUTES or minutes < 0.5:
            continue
        before = _value_at(humidity, start)
        after = _value_at(humidity, end + HOUR)
        if before is not None and after is not None:
            result.append(AiringEvent(start, minutes, before, after))
    return result


def fit(airings: list[AiringEvent]) -> AiringModel | None:
    """Least squares over TAUS; None with too few airings or without effect."""
    if len(airings) < MIN_EVENTS:
        return None
    best, best_error = None, math.inf
    for tau in TAUS:
        sum_yf = sum_ff = 0.0
        for e in airings:
            f = 1 - math.exp(-e.minutes / tau)
            sum_yf += (e.before - e.after) * f
            sum_ff += f * f
        if sum_ff <= 0:
            continue
        max_drop = sum_yf / sum_ff
        error = sum((e.before - e.after - max_drop * (1 - math.exp(-e.minutes / tau))) ** 2 for e in airings)
        if max_drop > 0 and error < best_error:
            best_error, best = error, AiringModel(tau, max_drop, len(airings))
    return best


def recommend(model: AiringModel, humidity: float, target: float = TARGET_HUMIDITY) -> int:
    """Minutes until humidity stays below target (rounded up to 5, MIN_RECOMMENDED to MAX_RECOMMENDED). If even long
    airing is not enough according to the model, MAX_RECOMMENDED."""
    needed = humidity - max(target, MIN_TARGET_HUMIDITY)
    if needed <= 0:
        return MIN_RECOMMENDED
    if needed >= model.max_drop * 0.95:
        return MAX_RECOMMENDED
    minutes = -model.tau * math.log(1 - needed / model.max_drop)
    rounded = math.ceil(minutes / 5) * 5
    return min(max(rounded, MIN_RECOMMENDED), MAX_RECOMMENDED)


def series(changes: Iterable[tuple[int, str]], start: int, max_points: int = MAX_POINTS) -> list[tuple[int, float]]:
    """Numeric curve from state changes (ms, state): values before start count from start, repeated values and
    non-numbers are dropped, thinned to max_points."""
    points: list[tuple[int, float]] = []
    for at, state in sorted(changes, key=lambda c: c[0]):
        try:
            value = float(state)
        except (TypeError, ValueError):
            continue
        if not math.isfinite(value):
            continue
        time = max(at, start)
        if points and points[-1][1] == value:
            continue
        points.append((time, value))
    if len(points) <= max_points:
        return points
    step = len(points) / max_points
    thinned = [points[int(i * step)] for i in range(max_points - 1)]
    thinned.append(points[-1])
    return thinned


def last_switch(changes: Iterable[tuple[int, str]]) -> tuple[int, bool] | None:
    """Since when a window is open ("on") or closed ("off"): time of the last real switch, from state changes (ms,
    state). Other states (unavailable, unknown - e.g. during a restart) and repeated states are skipped, so a restart
    does not reset the time. Without a switch in the history: the first known time (the window has been like that at
    least since then). None without any "on"/"off"."""
    result = None
    for at, state in sorted(changes, key=lambda c: c[0]):
        if state not in ("on", "off"):
            continue
        is_open = state == "on"
        if result is None or result[1] != is_open:
            result = (at, is_open)
    return result


def open_intervals(windows: Iterable[Iterable[tuple[int, str]]], start: int, end: int) -> list[tuple[int, int]]:
    """Times with at least one window open ("on"), overlapping ones merged; still open = until end."""
    intervals = []
    for changes in windows:
        open_since = None
        for at, state in sorted(changes, key=lambda c: c[0]):
            time = max(at, start)
            if state == "on":
                if open_since is None:
                    open_since = time
            elif open_since is not None:
                intervals.append((open_since, time))
                open_since = None
        if open_since is not None:
            intervals.append((open_since, end))
    merged: list[list[int]] = []
    for a, b in sorted((i for i in intervals if i[1] > i[0]), key=lambda i: i[0]):
        if merged and a <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], b)
        else:
            merged.append([a, b])
    return [(a, b) for a, b in merged]
