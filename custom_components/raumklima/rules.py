"""Room climate rules: humid air physics and the verdict per room. Pure functions, no Home Assistant imports.

A room is too humid from HUMID_HIGH % relative humidity or when the coldest corner (estimate) reaches CORNER_WARN %;
from HUMID_URGENT % relative humidity it is urgent (only urgent rooms get a push). The corner alone is never urgent.
Airing only helps if the outside air carries at least ABSOLUTE_MARGIN g/m³ less water. The corner uses the temperature
factor 0.7 (DIN 4108-2, minimum for thermal bridges) - a cautious estimate, good walls are warmer. Rooms without a window
contact count as inner rooms (no outside wall) and get no corner estimate.

Ported from the home app (AschauerDev.Home.Climate.ClimateRules, 2026-12-07). Changed since: urgent from 65 % (was 70 %)
and no longer from 80 % at the corner - in frost that held for ordinary room air and sent a push every 3 hours.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import datetime

from .learning import TARGET_HUMIDITY, AiringModel, recommend

HUMID_HIGH = 60.0
HUMID_URGENT = 65.0
DRY = 35.0
CORNER_FACTOR = 0.7
CORNER_WARN = 70.0
ABSOLUTE_MARGIN = 1.0

# Below this outside temperature an open window only cools the room (heating season).
HEATING_BELOW = 15.0
# This much longer than recommended may a window stay open before "close" applies.
GRACE_MINUTES = 5

# Verdicts = states of the room sensors. Fixed keys (automations depend on them), translated in the UI.
NO_DATA = "keine_daten"
OK = "ok"
VENTILATE = "lueften"
POINTLESS = "nutzlos"
AIRING = "offen"
CLOSE_WINDOW = "schliessen"
TOO_DRY = "trocken"
VERDICTS = [VENTILATE, CLOSE_WINDOW, AIRING, POINTLESS, TOO_DRY, OK, NO_DATA]


def saturation_pressure(t: float) -> float:
    """Saturation vapour pressure in hPa at t °C (Magnus, over water)."""
    return 6.112 * math.exp(17.62 * t / (243.12 + t))


def absolute(t: float, rh: float) -> float:
    """Absolute humidity in g/m³."""
    return 216.7 * (rh / 100 * saturation_pressure(t)) / (273.15 + t)


def dew_point(t: float, rh: float) -> float:
    g = math.log(max(rh, 0.1) / 100) + 17.62 * t / (243.12 + t)
    return 243.12 * g / (17.62 - g)


def at(t: float, rh: float, surface: float) -> float:
    """Relative humidity (%) of the same air cooled down to surface °C."""
    return rh * saturation_pressure(t) / saturation_pressure(surface)


def recommended_minutes(outdoor_temperature: float | None) -> int:
    """How long airing with the window wide open is enough - the colder, the faster the air is exchanged."""
    t = outdoor_temperature
    if t is None:
        return 10
    if t <= 0:
        return 5
    if t <= 10:
        return 10
    if t <= 15:
        return 15
    if t <= 20:
        return 20
    return 25


@dataclass(frozen=True)
class WindowState:
    entity_id: str
    name: str
    open: bool | None
    since: datetime | None


@dataclass(frozen=True)
class Outdoor:
    temperature: float | None
    humidity: float | None
    source: str | None = None


@dataclass(frozen=True)
class RoomInput:
    """humidity_before_airing: humidity before the window was opened - while airing it is the basis of the
    recommendation, not the falling value."""

    id: str
    name: str
    temperature: float | None
    humidity: float | None
    windows: list[WindowState] = field(default_factory=list)
    model: AiringModel | None = None
    humidity_before_airing: float | None = None


@dataclass(frozen=True)
class RoomStatus:
    """corner_humidity: estimated humidity at the coldest corner, None without outside temperature, for inner rooms or
    when it is not colder outside. open_minutes: longest open window. aired_minutes_ago: since when the last closed
    window is shut (None: no window, all open or unknown). learned_from: recommended_minutes learned from that many
    airings (None: table by outside temperature)."""

    id: str
    name: str
    temperature: float | None
    humidity: float | None
    absolute_humidity: float | None
    dew_point: float | None
    corner_humidity: float | None
    verdict: str
    urgent: bool
    open_minutes: int | None
    recommended_minutes: int | None
    aired_minutes_ago: int | None
    windows: list[WindowState]
    learned_from: int | None = None


def _minutes(now: datetime, since: datetime) -> int:
    return max(0, int((now - since).total_seconds() // 60))


def evaluate(room: RoomInput, outdoor: Outdoor, now: datetime) -> RoomStatus:
    t, rh = room.temperature, room.humidity
    abs_in = absolute(t, rh) if t is not None and rh is not None else None
    dew = dew_point(t, rh) if t is not None and rh is not None else None
    corner = None
    target = TARGET_HUMIDITY
    tout = outdoor.temperature
    if room.windows and t is not None and rh is not None and tout is not None and tout < t:
        surface = tout + CORNER_FACTOR * (t - tout)
        corner = min(100.0, at(t, rh, surface))
        # Target for airing: the corner below CORNER_WARN as well.
        target = min(target, CORNER_WARN * saturation_pressure(surface) / saturation_pressure(t))

    any_open = any(w.open is True for w in room.windows)
    basis = (room.humidity_before_airing if room.humidity_before_airing is not None else rh) if any_open else rh
    learned = room.model is not None and basis is not None
    recommended = recommend(room.model, basis, target) if learned else recommended_minutes(tout)
    open_minutes = max((_minutes(now, w.since) for w in room.windows if w.open is True and w.since), default=None)
    aired_ago = min((_minutes(now, w.since) for w in room.windows if w.open is False and w.since), default=None)

    humid = (rh is not None and rh >= HUMID_HIGH) or (corner is not None and corner >= CORNER_WARN)
    # The corner only makes a room too humid, never urgent: with the cautious factor it is above 80 % on every frosty
    # day at ordinary 55 %, and urgent means a push.
    urgent = rh is not None and rh >= HUMID_URGENT
    abs_out = absolute(tout, outdoor.humidity) if tout is not None and outdoor.humidity is not None else None
    helps = abs_in is None or abs_out is None or abs_out <= abs_in - ABSOLUTE_MARGIN

    if any_open:
        cold = tout is None or tout < HEATING_BELOW
        verdict = CLOSE_WINDOW if cold and open_minutes is not None and open_minutes > recommended + GRACE_MINUTES else AIRING
    elif rh is None:
        verdict = NO_DATA
    elif humid:
        verdict = VENTILATE if helps else POINTLESS
    elif rh < DRY:
        verdict = TOO_DRY
    else:
        verdict = OK

    return RoomStatus(
        id=room.id,
        name=room.name,
        temperature=t,
        humidity=rh,
        absolute_humidity=abs_in,
        dew_point=dew,
        corner_humidity=corner,
        verdict=verdict,
        urgent=humid and urgent,
        open_minutes=open_minutes,
        recommended_minutes=recommended if verdict in (VENTILATE, AIRING, CLOSE_WINDOW) else None,
        aired_minutes_ago=aired_ago,
        windows=list(room.windows),
        learned_from=room.model.count if learned else None,
    )
