"""Setup: weather entity for the outside values and the notify service. The rooms are suggested from the entity names
(suggest.py) and can be changed in the options.

Options (menu): add, edit and remove rooms, take over missing rooms from Home Assistant, settings (weather entity,
notifications). Everything is stored in the entry options; a change reloads the entry.
"""

from __future__ import annotations

import uuid
from typing import Any

import voluptuous as vol
from homeassistant.config_entries import ConfigEntry, ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.selector import (
    BooleanSelector,
    EntityFilterSelectorConfig,
    EntitySelector,
    EntitySelectorConfig,
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
)

from .const import (
    CONF_NOTIFY,
    CONF_NOTIFY_URL,
    CONF_NOTIFY_VENTILATE,
    CONF_NOTIFY_WINDOW,
    CONF_ROOMS,
    CONF_WEATHER,
    DEFAULT_NOTIFY_URL,
    DOMAIN,
    MAX_WINDOWS,
    ROOM_HUMIDITY,
    ROOM_ID,
    ROOM_NAME,
    ROOM_TEMPERATURE,
    ROOM_WINDOWS,
)
from .suggest import KIND_HUMIDITY, KIND_TEMPERATURE, KIND_WINDOW, MAX_NAME, suggest, suggest_by_area

WEATHER = EntitySelector(EntitySelectorConfig(domain="weather"))
TEMPERATURE = EntitySelector(EntitySelectorConfig(filter=EntityFilterSelectorConfig(domain="sensor", device_class="temperature")))
HUMIDITY = EntitySelector(EntitySelectorConfig(filter=EntityFilterSelectorConfig(domain="sensor", device_class="humidity")))
WINDOWS = EntitySelector(EntitySelectorConfig(
    filter=[EntityFilterSelectorConfig(domain="binary_sensor", device_class=c) for c in ("window", "door", "opening")],
    multiple=True,
))


def _notify_options(hass: HomeAssistant) -> list[SelectOptionDict]:
    services = sorted(hass.services.async_services_for_domain("notify"))
    return [SelectOptionDict(value="", label="—")] + [
        SelectOptionDict(value=f"notify.{s}", label=f"notify.{s}") for s in services if s not in ("send_message",)
    ]


def _default_notify(hass: HomeAssistant) -> str:
    """The first phone of the companion app (one carried along, not a tablet), otherwise the first device."""
    mobile = [s for s in sorted(hass.services.async_services_for_domain("notify")) if s.startswith("mobile_app_")]
    phones = [s for s in mobile if "phone" in s or "handy" in s or "pixel" in s or "galaxy" in s]
    return f"notify.{(phones or mobile)[0]}" if mobile else ""


def _settings_schema(hass: HomeAssistant, values: dict[str, Any]) -> vol.Schema:
    return vol.Schema({
        vol.Required(CONF_WEATHER, default=values.get(CONF_WEATHER, "")): WEATHER,
        vol.Optional(CONF_NOTIFY, default=values.get(CONF_NOTIFY, "")): SelectSelector(SelectSelectorConfig(
            options=_notify_options(hass), mode=SelectSelectorMode.DROPDOWN, custom_value=True)),
        vol.Optional(CONF_NOTIFY_VENTILATE, default=values.get(CONF_NOTIFY_VENTILATE, True)): BooleanSelector(),
        vol.Optional(CONF_NOTIFY_WINDOW, default=values.get(CONF_NOTIFY_WINDOW, True)): BooleanSelector(),
        vol.Optional(CONF_NOTIFY_URL, default=values.get(CONF_NOTIFY_URL, DEFAULT_NOTIFY_URL)): TextSelector(),
    })


def climate_entities(hass: HomeAssistant) -> list[tuple[str | None, str, str, str]]:
    """(area name or None, entity_id, name, kind) of all temperature/humidity sensors and window/door contacts.
    Diagnostic/config entities (e.g. device temperatures), hidden and disabled ones are left out."""
    entities, devices, areas = er.async_get(hass), dr.async_get(hass), ar.async_get(hass)
    result = []
    for state in hass.states.async_all(["sensor", "binary_sensor"]):
        device_class = state.attributes.get("device_class")
        if state.domain == "sensor" and device_class in (KIND_HUMIDITY, KIND_TEMPERATURE):
            kind = device_class
        elif state.domain == "binary_sensor" and device_class in ("window", "door", "opening"):
            kind = KIND_WINDOW
        else:
            continue
        entry = entities.async_get(state.entity_id)
        if entry is not None and (entry.entity_category or entry.hidden_by or entry.disabled_by):
            continue
        area_id = entry.area_id if entry else None
        if area_id is None and entry is not None and entry.device_id:
            device = devices.async_get(entry.device_id)
            area_id = device.area_id if device else None
        area = areas.async_get_area(area_id) if area_id else None
        result.append((area.name if area else None, state.entity_id, state.name, kind))
    return result


def suggested_rooms(hass: HomeAssistant, existing: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Rooms with a humidity sensor that are not configured yet (by name): per area, entities without area by name."""
    found = climate_entities(hass)
    rooms = suggest_by_area([(a, i, n, k) for a, i, n, k in found if a])
    rooms += suggest([(i, n, k) for a, i, n, k in found if not a])
    known = {r[ROOM_NAME].casefold() for r in existing}
    result = []
    for s in rooms:
        if s.humidity and s.name.casefold() not in known:
            known.add(s.name.casefold())
            result.append({ROOM_ID: uuid.uuid4().hex, ROOM_NAME: s.name, ROOM_TEMPERATURE: s.temperature,
                           ROOM_HUMIDITY: s.humidity, ROOM_WINDOWS: s.windows[:MAX_WINDOWS]})
    return result


def validate_room(user_input: dict[str, Any]) -> dict[str, str]:
    errors = {}
    name = (user_input.get(ROOM_NAME) or "").strip()
    if not name or len(name) > MAX_NAME:
        errors[ROOM_NAME] = "invalid_name"
    humidity = user_input.get(ROOM_HUMIDITY) or ""
    if not humidity.startswith("sensor."):
        errors[ROOM_HUMIDITY] = "humidity_required"
    temperature = user_input.get(ROOM_TEMPERATURE) or ""
    if temperature and not temperature.startswith("sensor."):
        errors[ROOM_TEMPERATURE] = "invalid_entity"
    windows = user_input.get(ROOM_WINDOWS) or []
    if len(windows) > MAX_WINDOWS or any(not w.startswith("binary_sensor.") for w in windows):
        errors[ROOM_WINDOWS] = "invalid_windows"
    return errors


def _room_schema(room: dict[str, Any]) -> vol.Schema:
    def default(key: str, fallback: Any) -> dict[str, Any]:
        value = room.get(key)
        return {"default": value} if value else ({"default": fallback} if fallback is not None else {})

    return vol.Schema({
        vol.Required(ROOM_NAME, **default(ROOM_NAME, None)): TextSelector(),
        vol.Optional(ROOM_TEMPERATURE, **default(ROOM_TEMPERATURE, None)): TEMPERATURE,
        vol.Required(ROOM_HUMIDITY, **default(ROOM_HUMIDITY, None)): HUMIDITY,
        vol.Optional(ROOM_WINDOWS, default=room.get(ROOM_WINDOWS) or []): WINDOWS,
    })


def _clean_room(room_id: str, user_input: dict[str, Any]) -> dict[str, Any]:
    return {
        ROOM_ID: room_id,
        ROOM_NAME: user_input[ROOM_NAME].strip(),
        ROOM_TEMPERATURE: user_input.get(ROOM_TEMPERATURE) or None,
        ROOM_HUMIDITY: user_input[ROOM_HUMIDITY],
        ROOM_WINDOWS: list(dict.fromkeys(user_input.get(ROOM_WINDOWS) or [])),
    }


class ClimateConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            options = {**user_input, CONF_ROOMS: suggested_rooms(self.hass, [])}
            return self.async_create_entry(title="Raumklima", data={}, options=options)
        weather = sorted(self.hass.states.async_entity_ids("weather"))
        defaults = {CONF_WEATHER: weather[0] if weather else "", CONF_NOTIFY: _default_notify(self.hass)}
        return self.async_show_form(step_id="user", data_schema=_settings_schema(self.hass, defaults))

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return ClimateOptionsFlow()


class ClimateOptionsFlow(OptionsFlow):
    def __init__(self) -> None:
        self._editing: str | None = None

    @property
    def _rooms(self) -> list[dict[str, Any]]:
        return list(self.config_entry.options.get(CONF_ROOMS, []))

    def _save(self, **changes: Any) -> ConfigFlowResult:
        return self.async_create_entry(data={**self.config_entry.options, **changes})

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        return self.async_show_menu(
            step_id="init", menu_options=["room_add", "room_select", "room_remove", "suggest", "settings"])

    async def async_step_settings(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            return self._save(**user_input)
        return self.async_show_form(step_id="settings", data_schema=_settings_schema(self.hass, dict(self.config_entry.options)))

    async def async_step_room_add(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors = {}
        if user_input is not None:
            errors = validate_room(user_input)
            if not errors:
                return self._save(**{CONF_ROOMS: [*self._rooms, _clean_room(uuid.uuid4().hex, user_input)]})
        return self.async_show_form(step_id="room_add", data_schema=_room_schema(user_input or {}), errors=errors)

    async def async_step_room_select(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            self._editing = user_input["room"]
            return await self.async_step_room_edit()
        options = [SelectOptionDict(value=r[ROOM_ID], label=r[ROOM_NAME]) for r in self._rooms]
        if not options:
            return self.async_abort(reason="no_rooms")
        return self.async_show_form(step_id="room_select", data_schema=vol.Schema({
            vol.Required("room"): SelectSelector(SelectSelectorConfig(options=options, mode=SelectSelectorMode.LIST)),
        }))

    async def async_step_room_edit(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        rooms = self._rooms
        room = next((r for r in rooms if r[ROOM_ID] == self._editing), None)
        if room is None:
            return self.async_abort(reason="no_rooms")
        errors = {}
        if user_input is not None:
            errors = validate_room(user_input)
            if not errors:
                changed = _clean_room(room[ROOM_ID], user_input)
                return self._save(**{CONF_ROOMS: [changed if r[ROOM_ID] == room[ROOM_ID] else r for r in rooms]})
        return self.async_show_form(
            step_id="room_edit", data_schema=_room_schema(user_input or room), errors=errors,
            description_placeholders={"room": room[ROOM_NAME]})

    async def async_step_room_remove(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            remove = set(user_input.get("rooms") or [])
            return self._save(**{CONF_ROOMS: [r for r in self._rooms if r[ROOM_ID] not in remove]})
        options = [SelectOptionDict(value=r[ROOM_ID], label=r[ROOM_NAME]) for r in self._rooms]
        if not options:
            return self.async_abort(reason="no_rooms")
        return self.async_show_form(step_id="room_remove", data_schema=vol.Schema({
            vol.Optional("rooms", default=[]): SelectSelector(SelectSelectorConfig(options=options, multiple=True)),
        }))

    async def async_step_suggest(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        found = suggested_rooms(self.hass, self._rooms)
        if user_input is not None:
            chosen = set(user_input.get("rooms") or [])
            return self._save(**{CONF_ROOMS: [*self._rooms, *[r for r in found if r[ROOM_NAME] in chosen]]})
        if not found:
            return self.async_abort(reason="nothing_to_suggest")
        names = [r[ROOM_NAME] for r in found]
        return self.async_show_form(step_id="suggest", data_schema=vol.Schema({
            vol.Optional("rooms", default=names): SelectSelector(SelectSelectorConfig(
                options=[SelectOptionDict(value=n, label=n) for n in names], multiple=True)),
        }), description_placeholders={"count": str(len(names))})
