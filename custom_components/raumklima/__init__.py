"""Raumklima: per room whether airing helps, how long, when to close the window again - and push notifications.

Too humid from 60 % or 70 % at the coldest corner of the outside wall (estimate after DIN 4108-2), urgent from 65 %.
Airing is only recommended if the outside air carries less water (g/m³). The airing time is learned per room from the
history. Rules and thresholds: rules.py, learning: learning.py, notifications: notify_rules.py.

Entities: sensor.raumklima (rooms to air now, everything as attributes) and sensor.raumklima_<room> (verdict).
Rooms, weather entity and notifications are set in the options; changing them reloads the entry.
"""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant

from .manager import ClimateManager

PLATFORMS = [Platform.SENSOR]

type ClimateConfigEntry = ConfigEntry[ClimateManager]


async def async_setup_entry(hass: HomeAssistant, entry: ClimateConfigEntry) -> bool:
    manager = ClimateManager(hass, entry)
    await manager.async_load()
    entry.runtime_data = manager
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    manager.async_start()
    entry.async_on_unload(manager.async_stop)
    entry.async_on_unload(entry.add_update_listener(_async_options_updated))
    return True


async def _async_options_updated(hass: HomeAssistant, entry: ClimateConfigEntry) -> None:
    """Rooms decide which entities exist and what is watched - reload."""
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: ClimateConfigEntry) -> bool:
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
