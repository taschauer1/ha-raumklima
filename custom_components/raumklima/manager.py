"""Reads the rooms' sensors and windows, evaluates them (rules.py), learns the airing effect from the recorder
(learning.py) and sends the push notifications (notify_rules.py).

Evaluated on every state change of a room's entity or the weather entity, and every TICK (open minutes count on).
Learned every LEARN_INTERVAL from LEARN_DAYS days of history, after start of Home Assistant and after the rooms
changed (options change reloads the entry). Models stay in memory only - after a restart they are learned again.
The same history gives each window the time of its last real switch, so open/aired minutes survive a restart.
Sent notification keys are stored (homeassistant.helpers.storage) so a restart does not send them twice.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from functools import partial
from typing import Any

from homeassistant.components.recorder import get_instance, history
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EVENT_HOMEASSISTANT_STARTED, UnitOfTemperature
from homeassistant.core import CoreState, Event, HomeAssistant, State, callback
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.event import async_call_later, async_track_state_change_event, async_track_time_interval
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from . import learning, notify_rules, rules
from .const import (
    CONF_NOTIFY,
    CONF_NOTIFY_URL,
    CONF_NOTIFY_VENTILATE,
    CONF_NOTIFY_WINDOW,
    CONF_ROOMS,
    CONF_WEATHER,
    DEFAULT_NOTIFY_URL,
    DOMAIN,
    LEARN_INTERVAL,
    LEARN_RETRY,
    ROOM_HUMIDITY,
    ROOM_ID,
    ROOM_NAME,
    ROOM_TEMPERATURE,
    ROOM_WINDOWS,
    SENT_KEEP,
    SIGNAL_UPDATED,
    STORAGE_VERSION,
    TICK,
)

_LOGGER = logging.getLogger(__name__)


@dataclass
class RoomLearning:
    events: int
    model: learning.AiringModel | None
    recent: list[learning.AiringEvent] = field(default_factory=list)


def _number(state: State | None, temperature: bool) -> float | None:
    if state is None:
        return None
    try:
        value = float(state.state)
    except (TypeError, ValueError):
        return None
    if temperature and state.attributes.get("unit_of_measurement") == UnitOfTemperature.FAHRENHEIT:
        value = (value - 32) * 5 / 9
    if not temperature and not 0 <= value <= 100:
        return None
    return value


def _is_open(state: State | None) -> bool | None:
    return None if state is None else {"on": True, "off": False}.get(state.state)


def _window(hass: HomeAssistant, entity_id: str, switched: tuple[datetime, bool] | None) -> rules.WindowState:
    """switched: last real switch from the history (see ClimateManager._switched) - used while the window is still in
    that state, because last_changed restarts with Home Assistant."""
    state = hass.states.get(entity_id)
    if state is None:
        return rules.WindowState(entity_id, entity_id, None, None)
    is_open = _is_open(state)
    since = switched[0] if switched is not None and switched[1] == is_open else state.last_changed
    return rules.WindowState(entity_id, state.name, is_open, since)


def _changes(items: list[Any]) -> list[tuple[int, str]]:
    """Recorder history (State objects, or with minimal_response dicts with state and last_changed) → (ms, state)."""
    result = []
    for item in items:
        if isinstance(item, State):
            result.append((int(item.last_changed.timestamp() * 1000), item.state))
        elif isinstance(item, dict):
            changed = item.get("last_changed")
            at = dt_util.parse_datetime(changed) if isinstance(changed, str) else None
            if at is not None:
                result.append((int(at.timestamp() * 1000), str(item.get("state"))))
    return result


class ClimateManager:
    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        self.hass = hass
        self.entry = entry
        self.statuses: list[rules.RoomStatus] = []
        self.outdoor = rules.Outdoor(None, None)
        self.models: dict[str, learning.AiringModel] = {}
        self.learned: dict[str, RoomLearning] = {}
        self.learned_at: datetime | None = None
        self.learn_error: str | None = None
        self._before_airing: dict[str, float] = {}
        # Per window: (time, open) of the last real switch. Filled from the history when learning, then kept up to date
        # by state changes - a restart (unavailable → off) is no switch, so "aired x min ago" survives it.
        self._switched: dict[str, tuple[datetime, bool]] = {}
        self._sent: dict[str, str] = {}
        self._store: Store[dict[str, Any]] = Store(hass, STORAGE_VERSION, f"{DOMAIN}.{entry.entry_id}")
        self._unsub: list[Any] = []
        self._retry: Any = None

    @property
    def rooms(self) -> list[dict[str, Any]]:
        return list(self.entry.options.get(CONF_ROOMS, []))

    def watched(self) -> list[str]:
        ids = [self.entry.options.get(CONF_WEATHER) or ""]
        for room in self.rooms:
            ids += [room.get(ROOM_TEMPERATURE) or "", room.get(ROOM_HUMIDITY) or "", *room.get(ROOM_WINDOWS, [])]
        return sorted({i for i in ids if i})

    async def async_load(self) -> None:
        data = await self._store.async_load() or {}
        self._sent = dict(data.get("sent", {}))
        self.evaluate()

    @callback
    def async_start(self) -> None:
        self._unsub.append(async_track_state_change_event(self.hass, self.watched(), self._on_change))
        self._unsub.append(async_track_time_interval(self.hass, self._on_tick, TICK))
        self._unsub.append(async_track_time_interval(self.hass, self._on_learn, LEARN_INTERVAL))
        if self.hass.state is CoreState.running:
            self.entry.async_create_background_task(self.hass, self.async_learn(), f"{DOMAIN}_learn")
        else:
            self._unsub.append(self.hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STARTED, self._on_learn))

    @callback
    def async_stop(self) -> None:
        for unsub in self._unsub:
            unsub()
        self._unsub.clear()
        if self._retry is not None:
            self._retry()
            self._retry = None

    @callback
    def _on_change(self, event: Event) -> None:
        entity_id = event.data.get("entity_id")
        known = self._switched.get(entity_id)
        new = event.data.get("new_state")
        is_open = _is_open(new)
        # Only a switch against the known state counts. Unknown yet (before the first learning): the history fills it.
        if known is not None and is_open is not None and is_open != known[1]:
            self._switched[entity_id] = (new.last_changed, is_open)
        self.evaluate()

    @callback
    def _on_tick(self, _now: datetime) -> None:
        self.evaluate()

    @callback
    def _on_learn(self, _arg: Any = None) -> None:
        self.entry.async_create_background_task(self.hass, self.async_learn(), f"{DOMAIN}_learn")

    def _read_outdoor(self) -> rules.Outdoor:
        entity_id = self.entry.options.get(CONF_WEATHER)
        state = self.hass.states.get(entity_id) if entity_id else None
        if state is None:
            return rules.Outdoor(None, None)
        t = state.attributes.get("temperature")
        rh = state.attributes.get("humidity")
        t = float(t) if isinstance(t, (int, float)) else None
        rh = float(rh) if isinstance(rh, (int, float)) else None
        if t is not None and state.attributes.get("temperature_unit") == UnitOfTemperature.FAHRENHEIT:
            t = (t - 32) * 5 / 9
        return rules.Outdoor(t, rh, state.name)

    @callback
    def evaluate(self) -> None:
        now = dt_util.utcnow()
        self.outdoor = self._read_outdoor()
        statuses = []
        for room in self.rooms:
            room_id = room[ROOM_ID]
            windows = [_window(self.hass, w, self._switched.get(w)) for w in room.get(ROOM_WINDOWS, [])]
            humidity = _number(self.hass.states.get(room.get(ROOM_HUMIDITY) or ""), temperature=False)
            before = None
            if all(w.open is not True for w in windows) and humidity is not None:
                self._before_airing[room_id] = humidity
            else:
                before = self._before_airing.get(room_id)
            statuses.append(rules.evaluate(rules.RoomInput(
                room_id,
                room[ROOM_NAME],
                _number(self.hass.states.get(room.get(ROOM_TEMPERATURE) or ""), temperature=True),
                humidity,
                windows,
                self.models.get(room_id),
                before,
            ), self.outdoor, now))
        self.statuses = statuses
        async_dispatcher_send(self.hass, SIGNAL_UPDATED)
        self._notify(dt_util.as_local(now))

    @callback
    def _notify(self, now_local: datetime) -> None:
        target = (self.entry.options.get(CONF_NOTIFY) or "").strip()
        if not target or "." not in target:
            return
        domain, service = target.split(".", 1)
        enabled = {
            notify_rules.CATEGORY_VENTILATE: self.entry.options.get(CONF_NOTIFY_VENTILATE, True),
            notify_rules.CATEGORY_WINDOW: self.entry.options.get(CONF_NOTIFY_WINDOW, True),
        }
        due = [n for n in notify_rules.climate(self.statuses, now_local) if enabled.get(n.category) and n.key not in self._sent]
        if not due:
            return
        if not self.hass.services.has_service(domain, service):
            _LOGGER.warning("Notification service %s not found - %d notification(s) not sent", target, len(due))
            return
        url = self.entry.options.get(CONF_NOTIFY_URL) or DEFAULT_NOTIFY_URL
        for n in due:
            self._sent[n.key] = dt_util.utcnow().isoformat()
            self.hass.async_create_task(self.hass.services.async_call(
                domain, service, {"title": n.title, "message": n.message, "data": {"url": url, "clickAction": url}},
                blocking=False))
            _LOGGER.info("Notification %s: %s", n.category, n.title)
        cutoff = dt_util.utcnow() - SENT_KEEP
        self._sent = {k: v for k, v in self._sent.items() if (dt_util.parse_datetime(v) or cutoff) > cutoff}
        self._store.async_delay_save(lambda: {"sent": self._sent}, 5)

    async def async_learn(self) -> None:
        try:
            await self._learn()
            self.learn_error = None
        except Exception as ex:  # noqa: BLE001 - learning must never break the evaluation
            _LOGGER.warning("Airing effect not learned: %s", ex)
            self.learn_error = str(ex)
            if self._retry is None:
                self._retry = async_call_later(self.hass, LEARN_RETRY, self._on_retry)
        self.evaluate()

    @callback
    def _on_retry(self, _now: datetime) -> None:
        self._retry = None
        self._on_learn()

    async def _learn(self) -> None:
        now = dt_util.utcnow()
        start = now - timedelta(days=learning.LEARN_DAYS)
        rooms = [r for r in self.rooms if r.get(ROOM_HUMIDITY) and r.get(ROOM_WINDOWS)]
        windows = sorted({w for r in self.rooms for w in r.get(ROOM_WINDOWS, [])})
        ids = sorted({e for r in rooms for e in [r[ROOM_HUMIDITY], *r[ROOM_WINDOWS]]} | set(windows))
        found: dict[str, list[Any]] = {}
        if ids:
            found = await get_instance(self.hass).async_add_executor_job(partial(
                history.get_significant_states, self.hass, start, now, ids,
                include_start_time_state=True, significant_changes_only=False, minimal_response=True,
                no_attributes=True))
        start_ms, now_ms = int(start.timestamp() * 1000), int(now.timestamp() * 1000)
        models: dict[str, learning.AiringModel] = {}
        learned: dict[str, RoomLearning] = {}
        for room in self.rooms:
            airings: list[learning.AiringEvent] = []
            if room in rooms:
                humidity = learning.series(_changes(found.get(room[ROOM_HUMIDITY], [])), start_ms, max_points=10**9)
                opened = learning.open_intervals(
                    [_changes(found.get(w, [])) for w in room[ROOM_WINDOWS]], start_ms, now_ms)
                airings = learning.events(humidity, opened, now_ms)
            model = learning.fit(airings)
            if model is not None:
                models[room[ROOM_ID]] = model
            learned[room[ROOM_ID]] = RoomLearning(len(airings), model, sorted(airings, key=lambda e: -e.start)[:10])
        switched = {}
        for w in windows:
            last = learning.last_switch(_changes(found.get(w, [])))
            current = _is_open(self.hass.states.get(w))
            if last is not None and last[1] == current:
                switched[w] = (dt_util.utc_from_timestamp(last[0] / 1000), last[1])
        self.models, self.learned, self.learned_at = models, learned, now
        self._switched = switched
        _LOGGER.info("Airing learned: %s", ", ".join(
            f"{r[ROOM_NAME]} {learned[r[ROOM_ID]].events}x"
            + (f" (tau {m.tau} min, max {m.max_drop:.1f})" if (m := learned[r[ROOM_ID]].model) else "")
            for r in self.rooms))
