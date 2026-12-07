"""Same cases and numbers as the home app's ClimateHistoryTests and AiringLearningTests (2026-12-07)."""

import math
from datetime import datetime, timezone

import pytest

from raumklima import learning

MIN = 60_000
T0 = int(datetime(2026, 11, 1, 8, 0, tzinfo=timezone.utc).timestamp() * 1000)
FROM = int(datetime(2026, 11, 15, 0, 0, tzinfo=timezone.utc).timestamp() * 1000)
TO = FROM + 24 * 60 * MIN


def c(minutes, state):
    return FROM + minutes * MIN, state


def airing(day, minutes, drop):
    """One airing on day `day`, `minutes` long; 64 % before, 64 - drop one hour after."""
    start = T0 + day * 1440 * MIN
    end = start + int(minutes * MIN)
    return [(start - 30 * MIN, 64), (start + 2 * MIN, 64 - drop - 5), (end + 30 * MIN, 64 - drop)], (start, end)


def days(*airings):
    humidity, opened = [], []
    for i, (minutes, drop) in enumerate(airings):
        h, o = airing(i, minutes, drop)
        humidity += h
        opened.append(o)
    return humidity, opened


def test_last_switch_ignores_restarts():
    # Closed at 10, restart at 50 (unavailable, then off again with a new last_changed): still closed since 10.
    assert learning.last_switch([c(0, "on"), c(10, "off"), c(50, "unavailable"), c(51, "off")]) == (FROM + 10 * MIN, False)
    # Opened again after the restart: open since 60.
    assert learning.last_switch([c(10, "off"), c(50, "unknown"), c(51, "off"), c(60, "on")]) == (FROM + 60 * MIN, True)
    # No switch in the history: at least since the first known time.
    assert learning.last_switch([c(-30, "off"), c(40, "off")]) == (FROM - 30 * MIN, False)
    assert learning.last_switch([c(0, "unavailable")]) is None
    assert learning.last_switch([]) is None


def test_curve_without_repeats_and_from_start():
    # The first entry lies before the range (state at the start) - counts from FROM.
    s = learning.series([c(-30, "63"), c(10, "63"), c(20, "unavailable"), c(30, "61")], FROM)
    assert [p[0] for p in s] == [FROM, FROM + 30 * MIN]
    assert [p[1] for p in s] == [63.0, 61.0]


def test_curve_is_thinned():
    many = [c(i, str(40 + i % 20)) for i in range(5000)]
    s = learning.series(many, FROM)
    assert len(s) == learning.MAX_POINTS
    assert s[-1][0] == FROM + 4999 * MIN


def test_open_times_merged():
    a = [c(-60, "off"), c(60, "on"), c(70, "off"), c(600, "on")]
    b = [c(65, "on"), c(80, "off")]
    opened = learning.open_intervals([a, b], FROM, TO)
    assert len(opened) == 2
    assert opened[0] == (FROM + 60 * MIN, FROM + 80 * MIN)
    # Still open: until now.
    assert opened[1][1] == TO


def test_airings_with_value_one_hour_after():
    humidity, opened = days((5, 2), (20, 6))
    now = T0 + 10 * 1440 * MIN
    found = learning.events(humidity, opened, now)
    assert [(e.minutes, e.before, e.after) for e in found] == [(5.0, 64, 62), (20.0, 64, 58)]
    # Less than an hour ago: not counted.
    assert len(learning.events(humidity, opened, opened[1][1] + 30 * MIN)) == 1
    # Aired again right after: the first does not count.
    close = [opened[0], (opened[0][1] + 20 * MIN, opened[0][1] + 25 * MIN)]
    assert all(e.start != opened[0][0] for e in learning.events(humidity, close, now))


def test_learns_effect_and_recommends_duration():
    # True effect: max 12 points, tau 15 min.
    def true(m):
        return 12 * (1 - math.exp(-m / 15))

    humidity, opened = days(*[(m, true(m)) for m in (3, 6, 10, 30, 60)])
    model = learning.fit(learning.events(humidity, opened, T0 + 30 * 1440 * MIN))
    assert model is not None
    assert model.tau == 15
    assert model.max_drop == pytest.approx(12, abs=0.05)
    assert model.count == 5

    # 63 % → below 57 %: 6 points, -15·ln(1-6/12) = 10.4 → 15 min.
    assert learning.recommend(model, 63) == 15
    assert learning.recommend(model, 55) == learning.MIN_RECOMMENDED
    # Never aim below 40 %: 50 % with target 30 → only 10 points.
    assert learning.recommend(model, 50, 40) == learning.recommend(model, 50, 30)
    # 12 points are not quite reachable according to the model: upper limit.
    assert learning.recommend(model, 75) == learning.MAX_RECOMMENDED


def test_too_few_or_ineffective_airings():
    humidity, opened = days((5, 2), (10, 3))
    assert learning.fit(learning.events(humidity, opened, T0 + 30 * 1440 * MIN)) is None
    h2, o2 = days((5, -1), (10, -2), (15, -1))
    assert learning.fit(learning.events(h2, o2, T0 + 30 * 1440 * MIN)) is None
