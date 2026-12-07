"""Suggested rooms. Pure functions, no Home Assistant imports.

suggest_by_area: one room per area (the usual way in Home Assistant). suggest: for entities without an area, from the
names: "… Luftfeuchtigkeit X", "… Temperatur X" and "Fenster X" at the end of the name give room X (e.g. "BLU H&T Bad
Luftfeuchtigkeit Bad"). X must start upper case and contain no brackets - "Temperatur der Düse" (3D printer) and
"Temperatur (OWM)" are no rooms. If a room has several, the first by name wins.

Ported from the home app (ClimateService.Suggest, 2026-12-07).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

KIND_HUMIDITY = "humidity"
KIND_TEMPERATURE = "temperature"
KIND_WINDOW = "window"

_ROOM_NAME = re.compile(r"(?:^|\s)(?P<word>Luftfeuchtigkeit|Temperatur|Fenster) (?P<room>[^()]+)$", re.IGNORECASE)
_WORDS = {KIND_HUMIDITY: "luftfeuchtigkeit", KIND_TEMPERATURE: "temperatur", KIND_WINDOW: "fenster"}
MAX_NAME = 100


@dataclass
class SuggestedRoom:
    name: str
    temperature: str | None = None
    humidity: str | None = None
    windows: list[str] = field(default_factory=list)


# Sensors that measure somewhere else than the room air, or only roughly: taken only if the area has nothing better.
_SECOND_CHOICE = ("thermostat", "heizkörper", "awtrix", "luftbefeuchter", "anzeige", "display", "bewegungsmelder")


# Outside areas are no rooms (their values come from integrations like Flightradar24 or the weather), and a dew point is
# no air temperature even though its device class is temperature.
_OUTSIDE_AREA = re.compile(r"\b(im freien|draußen|draussen|außen|aussen|outdoor|outside|garten|garden|terrasse|terrace)\b", re.IGNORECASE)
_NOT_AIR = ("taupunkt", "dewpoint", "dew point", "dew_point")


def _is_air(entity_id: str, name: str) -> bool:
    text = f"{entity_id} {name}".casefold()
    return not any(word in text for word in _NOT_AIR)


def _rank(name: str) -> int:
    lower = name.casefold()
    if "klimasensor" in lower:
        return 0
    return 2 if any(word in lower for word in _SECOND_CHOICE) else 1


def suggest_by_area(entities: list[tuple[str, str, str, str]]) -> list[SuggestedRoom]:
    """entities: (area name, entity_id, friendly name, kind). One room per area with a humidity sensor, except outside
    areas ("Im Freien", "Garten", ...); dew points are skipped. Per kind the best sensor ("Klimasensor …" before ordinary ones before thermostats, displays, humidifiers), all windows."""
    areas: dict[str, list[tuple[str, str, str]]] = {}
    for area, entity_id, name, kind in entities:
        if _OUTSIDE_AREA.search(area) or not _is_air(entity_id, name):
            continue
        areas.setdefault(area, []).append((entity_id, name, kind))
    rooms = []
    for area, items in areas.items():
        def best(kind: str) -> str | None:
            found = sorted((i for i in items if i[2] == kind), key=lambda i: (_rank(i[1]), i[1].casefold()))
            return found[0][0] if found else None

        humidity = best(KIND_HUMIDITY)
        if humidity is None:
            continue
        windows = sorted(i[0] for i in items if i[2] == KIND_WINDOW)
        rooms.append(SuggestedRoom(area[:MAX_NAME], best(KIND_TEMPERATURE), humidity, windows))
    return sorted(rooms, key=lambda r: r.name.casefold())


def suggest(entities: list[tuple[str, str, str]]) -> list[SuggestedRoom]:
    """entities: (entity_id, friendly name, kind) with kind humidity/temperature/window."""
    rooms: dict[str, SuggestedRoom] = {}
    for entity_id, name, kind in sorted(entities, key=lambda e: e[1].casefold()):
        word = _WORDS.get(kind)
        match = _ROOM_NAME.search(name) if word else None
        if not match or match.group("word").lower() != word:
            continue
        room = match.group("room").strip()
        if not room or not room[0].isupper() or len(room) > MAX_NAME:
            continue
        entry = rooms.setdefault(room.casefold(), SuggestedRoom(room))
        if kind == KIND_HUMIDITY:
            entry.humidity = entry.humidity or entity_id
        elif kind == KIND_TEMPERATURE:
            entry.temperature = entry.temperature or entity_id
        else:
            entry.windows.append(entity_id)
    return sorted(rooms.values(), key=lambda r: r.name.casefold())
