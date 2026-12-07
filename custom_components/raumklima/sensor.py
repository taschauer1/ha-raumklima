"""sensor.raumklima: number of rooms where airing helps now, with outside values and all rooms as attributes (for the
dashboard card). sensor.raumklima_<room>: verdict per room (enum, fixed keys from rules.VERDICTS) with the values.

Attribute names are German and fixed, so automations do not depend on the language of Home Assistant.
"""

from __future__ import annotations

from typing import Any

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import rules
from .const import DOMAIN, ROOM_HUMIDITY, ROOM_ID, ROOM_NAME, ROOM_TEMPERATURE, SIGNAL_UPDATED
from .manager import ClimateManager


def _round(value: float | None, digits: int = 1) -> float | None:
    return None if value is None else round(value, digits)


def _iso(value: Any) -> str | None:
    return value.isoformat() if value is not None else None


def room_attributes(manager: ClimateManager, status: rules.RoomStatus, room: dict[str, Any]) -> dict[str, Any]:
    learned = manager.learned.get(status.id)
    return {
        "raum": status.name,
        "temperatur": _round(status.temperature),
        "feuchte": _round(status.humidity, 0),
        "absolute_feuchte": _round(status.absolute_humidity),
        "taupunkt": _round(status.dew_point),
        "feuchte_ecke": _round(status.corner_humidity, 0),
        "dringend": status.urgent,
        "offen_minuten": status.open_minutes,
        "empfohlene_minuten": status.recommended_minutes,
        "gelueftet_vor_minuten": status.aired_minutes_ago,
        "gelernt_aus": status.learned_from,
        "lueftungen_30_tage": learned.events if learned else None,
        "temperatur_sensor": room.get(ROOM_TEMPERATURE),
        "feuchte_sensor": room.get(ROOM_HUMIDITY),
        "fenster": [
            {"entity_id": w.entity_id, "name": w.name, "offen": w.open, "seit": _iso(w.since)} for w in status.windows
        ],
    }


async def async_setup_entry(hass: HomeAssistant, entry, async_add_entities: AddConfigEntryEntitiesCallback) -> None:
    manager: ClimateManager = entry.runtime_data
    entities: list[SensorEntity] = [SummarySensor(manager)]
    entities += [RoomSensor(manager, room) for room in manager.rooms]

    # Rooms removed in the options: drop their entities instead of leaving them unavailable.
    keep = {e.unique_id for e in entities}
    registry = er.async_get(hass)
    for item in er.async_entries_for_config_entry(registry, entry.entry_id):
        if item.domain == "sensor" and item.unique_id not in keep:
            registry.async_remove(item.entity_id)

    async_add_entities(entities)


class _Base(SensorEntity):
    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, manager: ClimateManager, key: str) -> None:
        self.manager = manager
        self._attr_unique_id = f"{manager.entry.entry_id}_{key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, manager.entry.entry_id)},
            name="Raumklima",
            entry_type=DeviceEntryType.SERVICE,
        )

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(async_dispatcher_connect(self.hass, SIGNAL_UPDATED, self.async_write_ha_state))


class SummarySensor(_Base):
    # Name of the device only: sensor.raumklima.
    _attr_name = None
    _attr_icon = "mdi:window-open-variant"

    def __init__(self, manager: ClimateManager) -> None:
        super().__init__(manager, "summary")

    @property
    def native_value(self) -> int:
        return sum(1 for s in self.manager.statuses if s.verdict == rules.VENTILATE)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        m = self.manager
        o = m.outdoor
        rooms = {r[ROOM_ID]: r for r in m.rooms}
        statuses = m.statuses

        def names(verdicts: tuple[str, ...]) -> list[str]:
            return [s.name for s in statuses if s.verdict in verdicts]

        abs_out = rules.absolute(o.temperature, o.humidity) if o.temperature is not None and o.humidity is not None else None
        return {
            "aussen_temperatur": _round(o.temperature),
            "aussen_feuchte": _round(o.humidity, 0),
            "aussen_absolute_feuchte": _round(abs_out),
            "aussen_quelle": o.source,
            "lueften": names((rules.VENTILATE,)),
            "schliessen": names((rules.CLOSE_WINDOW,)),
            "offen": names((rules.AIRING, rules.CLOSE_WINDOW)),
            "dringend": [s.name for s in statuses if s.urgent],
            "raeume": [
                {"id": s.id, "zustand": s.verdict, **room_attributes(m, s, rooms.get(s.id, {}))} for s in statuses
            ],
            "gelernt_am": _iso(m.learned_at),
            "lernfehler": m.learn_error,
        }


class RoomSensor(_Base):
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = rules.VERDICTS
    _attr_translation_key = "room"

    def __init__(self, manager: ClimateManager, room: dict[str, Any]) -> None:
        super().__init__(manager, f"room_{room[ROOM_ID]}")
        self.room_id = room[ROOM_ID]
        self.room = room
        self._attr_name = room[ROOM_NAME]

    def _status(self) -> rules.RoomStatus | None:
        return next((s for s in self.manager.statuses if s.id == self.room_id), None)

    @property
    def native_value(self) -> str | None:
        s = self._status()
        return s.verdict if s else None

    @property
    def icon(self) -> str:
        s = self._status()
        verdict = s.verdict if s else None
        return {
            rules.VENTILATE: "mdi:window-open-variant",
            rules.CLOSE_WINDOW: "mdi:window-closed-variant",
            rules.AIRING: "mdi:window-open",
            rules.POINTLESS: "mdi:water-alert",
            rules.TOO_DRY: "mdi:water-off-outline",
        }.get(verdict, "mdi:home-thermometer-outline")

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        s = self._status()
        return room_attributes(self.manager, s, self.room) if s else None
