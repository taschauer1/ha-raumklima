"""Same cases and numbers as the home app's ClimateTests (tests/HomeIpam.Tests/ClimateTests.cs, 2026-12-07)."""

from datetime import datetime, timedelta, timezone

import pytest

from raumklima import notify_rules, rules
from raumklima.learning import MAX_RECOMMENDED, AiringModel
from raumklima.rules import Outdoor, RoomInput, WindowState
from raumklima.suggest import suggest

NOW = datetime(2026, 11, 15, 10, 0, tzinfo=timezone.utc)
WINTER = Outdoor(-1, 90, "OpenWeatherMap")


def opened(minutes, now=NOW):
    return WindowState("binary_sensor.fenster", "Fenster Schlafzimmer", True, now - timedelta(minutes=minutes))


def closed(minutes, now=NOW):
    return WindowState("binary_sensor.fenster", "Fenster Schlafzimmer", False, now - timedelta(minutes=minutes))


def room(t, rh, *windows, **kw):
    return RoomInput("r", "Schlafzimmer", t, rh, list(windows) or [closed(600)], **kw)


def inner(t, rh):
    """Inner room: no window contact."""
    return RoomInput("wc", "WC", t, rh, [])


def test_physics_matches_tables():
    # 20 °C / 50 %: 8.6 g/m³, dew point 9.3 °C.
    assert rules.absolute(20, 50) == pytest.approx(8.6, abs=0.05)
    assert rules.dew_point(20, 50) == pytest.approx(9.3, abs=0.05)
    # Cooled down to the dew point: 100 %.
    assert rules.at(20, 50, rules.dew_point(20, 50)) == pytest.approx(100, abs=0.5)


def test_humid_in_winter_means_ventilate():
    s = rules.evaluate(room(22, 63), WINTER, NOW)
    assert s.verdict == rules.VENTILATE
    # Corner at 15.1 °C: above 80 %, but the corner alone is not urgent (that would be every frosty day).
    assert s.corner_humidity > 80
    assert not s.urgent
    assert s.recommended_minutes == 5
    # Urgent from 65 % room air.
    assert rules.evaluate(room(22, 65), WINTER, NOW).urgent
    assert not rules.evaluate(room(22, 64), WINTER, NOW).urgent


def test_inner_room_without_corner():
    # With an outside wall 50 % is too much at the corner in frost, an inner room is fine.
    assert rules.evaluate(room(24, 50), WINTER, NOW).verdict == rules.VENTILATE
    s = rules.evaluate(inner(24, 50), WINTER, NOW)
    assert (s.verdict, s.corner_humidity) == (rules.OK, None)


def test_ok_at_normal_humidity():
    s = rules.evaluate(room(21, 45), WINTER, NOW)
    assert s.verdict == rules.OK
    assert not s.urgent
    assert s.recommended_minutes is None


def test_pointless_when_outside_is_more_humid():
    s = rules.evaluate(room(24, 65), Outdoor(26, 80), NOW)
    assert s.verdict == rules.POINTLESS
    # Warmer outside: no cold corner.
    assert s.corner_humidity is None


def test_open_window_first_airing_then_close():
    assert rules.evaluate(room(22, 63, opened(4)), WINTER, NOW).verdict == rules.AIRING
    # 5 min recommended + 5 min grace.
    assert rules.evaluate(room(22, 63, opened(10)), WINTER, NOW).verdict == rules.AIRING
    s = rules.evaluate(room(22, 63, opened(11)), WINTER, NOW)
    assert (s.verdict, s.open_minutes) == (rules.CLOSE_WINDOW, 11)
    # In summer it may stay open.
    assert rules.evaluate(room(24, 50, opened(120)), Outdoor(22, 50), NOW).verdict == rules.AIRING


def test_dry_and_no_data():
    assert rules.evaluate(room(22, 30), WINTER, NOW).verdict == rules.TOO_DRY
    assert rules.evaluate(room(None, None), WINTER, NOW).verdict == rules.NO_DATA


def test_notifications_by_day_and_per_opening():
    humid = rules.evaluate(room(22, 72, closed(600)), WINTER, NOW)
    window = rules.evaluate(room(22, 63, opened(30)), WINTER, NOW)
    morning = datetime(2026, 11, 15, 9, 15)

    found = notify_rules.climate([humid, window], morning)
    assert [n.category for n in found] == [notify_rules.CATEGORY_VENTILATE, notify_rules.CATEGORY_WINDOW]
    assert found[0].title == "Schlafzimmer lüften"
    assert found[0].message == "Schlafzimmer 72 % · 5 Minuten Stoßlüften reichen."
    assert found[1].title == "Fenster Schlafzimmer schließen"
    # Same 3-hour block: same key, so only once.
    assert found[0].key == notify_rules.climate([humid], morning + timedelta(hours=2))[0].key
    assert found[0].key != notify_rules.climate([humid], morning + timedelta(hours=3))[0].key
    # Just aired, or no window: no reminder.
    assert notify_rules.climate([rules.evaluate(room(22, 72, closed(30)), WINTER, NOW)], morning) == []
    assert notify_rules.climate([rules.evaluate(inner(22, 72), WINTER, NOW)], morning) == []
    assert rules.evaluate(room(22, 72, closed(30)), WINTER, NOW).aired_minutes_ago == 30
    # At night only the window.
    night = morning.replace(hour=23, minute=0)
    assert [n.category for n in notify_rules.climate([humid, window], night)] == [notify_rules.CATEGORY_WINDOW]


def test_rooms_from_the_names_in_home_assistant():
    found = suggest([
        ("sensor.bad_h", "BLU H&T Badezimmer Luftfeuchtigkeit Badezimmer", "humidity"),
        ("sensor.bad_t", "BLU H&T Badezimmer Temperatur Badezimmer", "temperature"),
        ("sensor.bad_wand", "Wandthermostat Badezimmer Temperatur", "temperature"),
        ("sensor.duese", "A1_03900D632214202 Temperatur der Düse", "temperature"),
        ("sensor.owm", "Temperatur (OWM)", "temperature"),
        ("binary_sensor.bad", "Fenster Badezimmer", "window"),
        ("binary_sensor.kueche", "Fenster Küche", "window"),
        ("binary_sensor.balkon", "Balkontür", "window"),
    ])
    assert [r.name for r in found] == ["Badezimmer", "Küche"]
    assert (found[0].temperature, found[0].humidity) == ("sensor.bad_t", "sensor.bad_h")
    assert found[0].windows == ["binary_sensor.bad"]
    assert (found[1].temperature, found[1].humidity) == (None, None)


def test_rooms_by_area_prefer_the_climate_sensor():
    from raumklima.suggest import suggest_by_area

    found = suggest_by_area([
        ("Schlafzimmer", "sensor.schlafzimmer_wandthermostat_luftfeuchtigkeit", "Wandthermostat Schlafzimmer Rel. Luftfeuchte", "humidity"),
        ("Schlafzimmer", "sensor.schlafzimmer_luftfeuchtigkeit", "Klimasensor Schlafzimmer Luftfeuchtigkeit", "humidity"),
        ("Schlafzimmer", "sensor.schlafzimmer_heizkoerper_temperatur", "Heizkörperthermostat Schlafzimmer Temperatur", "temperature"),
        ("Schlafzimmer", "sensor.schlafzimmer_temperatur", "Klimasensor Schlafzimmer Temperatur", "temperature"),
        ("Schlafzimmer", "binary_sensor.schlafzimmer_fenster", "Fenster Schlafzimmer", "window"),
        ("Wohnen/Essen", "sensor.wohnen_awtrix_luftfeuchtigkeit", "Awtrix Wohnzimmer Humidity", "humidity"),
        ("Wohnen/Essen", "sensor.wohnen_luftfeuchtigkeit", "Klimasensor Wohnzimmer Luftfeuchtigkeit", "humidity"),
        ("Wohnen/Essen", "binary_sensor.wohnen_balkontuer", "Balkontür", "window"),
        ("Küche", "binary_sensor.kueche_fenster", "Fenster Küche", "window"),
        ("Büro", "sensor.buero_luftbefeuchter_luftfeuchtigkeit", "Luftbefeuchter Büro Luftfeuchtigkeit", "humidity"),
        ("Im Freien", "sensor.flightradar24_airport_humidity", "Flightradar24 Airport humidity", "humidity"),
        ("Im Freien", "sensor.flightradar24_airport_dewpoint", "Flightradar24 Airport dewpoint", "temperature"),
        ("Keller", "sensor.keller_luftfeuchtigkeit", "Keller Luftfeuchtigkeit", "humidity"),
        ("Keller", "sensor.keller_taupunkt", "Keller Taupunkt", "temperature"),
    ])
    # Outside areas are no rooms, a dew point is no air temperature.
    assert [r.name for r in found] == ["Büro", "Keller", "Schlafzimmer", "Wohnen/Essen"]
    assert (found[1].temperature, found[1].humidity) == (None, "sensor.keller_luftfeuchtigkeit")
    bed = found[2]
    assert (bed.temperature, bed.humidity, bed.windows) == (
        "sensor.schlafzimmer_temperatur", "sensor.schlafzimmer_luftfeuchtigkeit", ["binary_sensor.schlafzimmer_fenster"])
    assert (found[3].humidity, found[3].windows) == ("sensor.wohnen_luftfeuchtigkeit", ["binary_sensor.wohnen_balkontuer"])
    # Only a humidifier: still a room, it is the only humidity there.
    assert found[0].humidity == "sensor.buero_luftbefeuchter_luftfeuchtigkeit"


def test_rules_use_what_was_learned():
    model = AiringModel(15, 12, 5)
    now = NOW

    def window(is_open, minutes):
        return WindowState("binary_sensor.f", "Fenster", is_open, now - timedelta(minutes=minutes))

    # Mild outside (12 °C): corner uncritical, target 57 % → 6 points → 15 min.
    mild = Outdoor(12, 70)
    s = rules.evaluate(RoomInput("b", "Bad", 22, 63, [window(False, 600)], model), mild, now)
    assert (s.verdict, s.recommended_minutes, s.learned_from) == (rules.VENTILATE, 15, 5)
    # In frost the corner should get below 70 % as well (target about 45 %) - the model says that is not quite possible.
    s = rules.evaluate(RoomInput("b", "Bad", 22, 57, [window(False, 600)], model), WINTER, now)
    assert s.recommended_minutes == MAX_RECOMMENDED

    # While airing, the humidity before opening counts (63), not the one already falling (52).
    s = rules.evaluate(RoomInput("b", "Bad", 22, 52, [window(True, 12)], model, 63), mild, now)
    assert (s.verdict, s.recommended_minutes) == (rules.AIRING, 15)
    # 15 + 5 min grace, then close.
    s = rules.evaluate(RoomInput("b", "Bad", 22, 50, [window(True, 21)], model, 63), mild, now)
    assert s.verdict == rules.CLOSE_WINDOW

    # Without a model: table (frost: 5 min).
    s = rules.evaluate(RoomInput("b", "Bad", 22, 63, [window(False, 600)]), WINTER, now)
    assert (s.recommended_minutes, s.learned_from) == (5, None)
