"""Constants of the Raumklima integration."""

from datetime import timedelta

DOMAIN = "raumklima"

CONF_WEATHER = "weather"
CONF_ROOMS = "rooms"
CONF_NOTIFY = "notify"
CONF_NOTIFY_VENTILATE = "notify_ventilate"
CONF_NOTIFY_WINDOW = "notify_window"
CONF_NOTIFY_URL = "notify_url"

# One room in the options: id (stable, part of the unique id), name, temperature, humidity, windows.
ROOM_ID = "id"
ROOM_NAME = "name"
ROOM_TEMPERATURE = "temperature"
ROOM_HUMIDITY = "humidity"
ROOM_WINDOWS = "windows"
MAX_WINDOWS = 10

DEFAULT_NOTIFY_URL = "/zu-hause/klima-energie"

SIGNAL_UPDATED = f"{DOMAIN}_updated"

# Re-evaluate at least this often (open minutes count on without a state change).
TICK = timedelta(seconds=30)
LEARN_INTERVAL = timedelta(hours=6)
LEARN_RETRY = timedelta(minutes=15)
# Remember sent notification keys this long (the ventilate key changes every 3 hours, the window key per opening).
SENT_KEEP = timedelta(days=2)
STORAGE_VERSION = 1
