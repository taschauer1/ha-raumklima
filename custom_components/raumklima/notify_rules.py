"""Which push notifications are due. Pure functions, no Home Assistant imports.

Ventilate: one notification for all rooms with a window that are urgently too humid, where airing helps and that were
not aired recently; rooms with an open window are missing anyway (verdict "offen"). Only between VENTILATE_FROM and
VENTILATE_UNTIL, at most once per block of VENTILATE_EVERY_HOURS (the key contains date and block).
Window: once per opening, as soon as "close" applies (key contains entity and opening time).
A notification with a key that was already sent is not sent again (the caller remembers the keys).

Ported from the home app (NotificationRules.Climate, 2026-12-07).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, time

from .rules import CLOSE_WINDOW, VENTILATE, RoomStatus

VENTILATE_FROM = time(8, 0)
VENTILATE_UNTIL = time(21, 0)
VENTILATE_EVERY_HOURS = 3
RECENTLY_AIRED_MINUTES = VENTILATE_EVERY_HOURS * 60

CATEGORY_VENTILATE = "lueften"
CATEGORY_WINDOW = "fenster"


@dataclass(frozen=True)
class Notification:
    category: str
    key: str
    title: str
    message: str


def _percent(value: float | None) -> str:
    return "–" if value is None else f"{value:.0f}"


def climate(rooms: list[RoomStatus], now_local: datetime) -> list[Notification]:
    """now_local: local time (time of day); durations come from the rooms."""
    result = []
    humid = [
        r for r in rooms
        if r.verdict == VENTILATE and r.urgent and r.windows
        and (r.aired_minutes_ago is None or r.aired_minutes_ago >= RECENTLY_AIRED_MINUTES)
    ]
    if humid and VENTILATE_FROM <= now_local.time() < VENTILATE_UNTIL:
        minutes = max(r.recommended_minutes or 10 for r in humid)
        rooms_text = ", ".join(f"{r.name} {_percent(r.humidity)} %" for r in humid)
        result.append(Notification(
            CATEGORY_VENTILATE,
            f"ventilate:{now_local:%Y-%m-%d}:{now_local.hour // VENTILATE_EVERY_HOURS}",
            f"{humid[0].name} lüften" if len(humid) == 1 else "Lüften empfohlen",
            f"{rooms_text} · {minutes} Minuten Stoßlüften reichen.",
        ))
    for r in rooms:
        if r.verdict != CLOSE_WINDOW:
            continue
        for w in r.windows:
            if w.open is True and w.since is not None:
                result.append(Notification(
                    CATEGORY_WINDOW,
                    f"window:{w.entity_id}:{int(w.since.timestamp())}",
                    f"{w.name} schließen",
                    f"Seit {r.open_minutes} Minuten offen - {r.recommended_minutes} Minuten reichen zum Lüften.",
                ))
    return result
