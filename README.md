# Raumklima for Home Assistant

Custom integration that tells you, per room, **whether airing helps right now, for how long, and when to close the
window again** - and sends a push notification when a room urgently needs airing or a window has been open too long.

It compares the water content of the air (absolute humidity, g/m³) inside and outside: airing only lowers humidity if
the outside air carries less water. In winter it also estimates the humidity at the coldest corner of the outside wall,
where mould starts. How long airing has to last is learned per room from your own airings.

## How it decides

| | Rule |
|---|---|
| Too humid | from 60 % relative humidity, or from 70 % at the coldest corner of the outside wall |
| Urgent | from 65 % relative humidity (only urgent rooms get a notification); the corner alone is never urgent - with the cautious factor it is above 80 % on every frosty day |
| Corner | surface temperature = outside + 0.7 · (inside − outside) (temperature factor after DIN 4108-2, a cautious minimum for thermal bridges); only for rooms with a window contact and when it is colder outside |
| Airing helps | the outside air carries at least 1 g/m³ less water than the room air |
| Airing time | table by outside temperature: 5 min up to 0 °C, 10 up to 10 °C, 15 up to 15 °C, 20 up to 20 °C, otherwise 25 |
| Learned time | from 3 airings in the last 30 days: what remains of the drop one hour after closing, fitted as max · (1 − e^(−minutes/τ)); target below 57 % and, in the cold, the corner below 70 % (never below 40 %), 5 to 30 minutes |
| Close the window | open longer than the airing time + 5 minutes while it is below 15 °C outside |
| Too dry | below 35 % |

Rooms without a window contact count as inner rooms (no outside wall, no corner estimate). While a window is open, the
recommendation uses the humidity from before opening, not the falling value.

## Entities

| Entity | Content |
|---|---|
| `sensor.raumklima` | Number of rooms where airing helps now. Attributes: `aussen_temperatur`, `aussen_feuchte`, `aussen_absolute_feuchte`, `lueften`, `schliessen`, `offen`, `dringend` (room names), `raeume` (everything per room, used by dashboard cards), `gelernt_am`, `lernfehler`. |
| `sensor.raumklima_<room>` | Verdict per room: `lueften`, `schliessen`, `offen`, `nutzlos`, `trocken`, `ok`, `keine_daten`. Attributes: `temperatur`, `feuchte`, `absolute_feuchte`, `taupunkt`, `feuchte_ecke`, `dringend`, `offen_minuten`, `empfohlene_minuten`, `gelueftet_vor_minuten`, `gelernt_aus`, `lueftungen_30_tage`, `fenster`. |

States and attribute names are German and fixed, so automations do not depend on the language of Home Assistant; the
states are translated in the UI (English, German).

## Notifications

With a notify service set (e.g. `notify.mobile_app_<phone>`):

- **Ventilate**: one notification for all rooms with a window that are urgently too humid, where airing helps and that
  were not aired in the last 3 hours. Only 8:00 to 21:00, at most once per 3-hour block.
- **Close the window**: once per opening, as soon as "close" applies.

Sent notifications are remembered across restarts, so nothing is sent twice.

## Installation

HACS: *HACS > ⋮ > Custom repositories*, add `https://github.com/taschauer1/ha-raumklima` as type *Integration*,
install *Raumklima*, restart Home Assistant. Manual: copy `custom_components/raumklima` to `/config/custom_components/`
and restart.

Requires Home Assistant 2026.3 or later.

## Setup

1. Settings → Devices & services → Add integration → **Raumklima**: weather entity for the outside values and the notify
   service. Rooms are suggested from your areas: one room per area with a humidity sensor; a sensor named
   "Klimasensor …" is preferred over thermostats, displays and humidifiers; diagnostic entities (device temperatures)
   are ignored. Entities without an area are matched by name ("… Luftfeuchtigkeit Bad", "Fenster Bad").
2. Options: add, edit or remove rooms, take over new areas, change weather and notifications. Changes reload the
   integration.

Needs the recorder (default) for learning; with a short `purge_keep_days` there is less to learn from.

## Development

The rules have no Home Assistant imports and are tested with plain pytest:

```
uv run --no-project --with pytest python -m pytest
```

Ported from the room climate page of the author's own home app (C#, 2026-11); the tests use the same cases and numbers.

## License

MIT
