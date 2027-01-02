"""Constants for the Toniebox integration."""


def is_tng_box(box: dict) -> bool:
    """Whether a Toniebox dict supports TNG-generation features (ICI/live control).

    The cloud's "generation" field only documents "classic", "rosered", "tng"
    (see API_DOC), but newer Toniebox 2 hardware reports other values there
    (e.g. "tb2g2") while still exposing the "tngSettings" feature flag. Check
    that flag instead of hardcoding "tng", so new generation strings keep
    working.
    """
    return "tngSettings" in (box.get("features") or [])


DOMAIN = "toniebox"
CONF_USERNAME = "username"
CONF_PASSWORD = "password"

# Coordinator
UPDATE_INTERVAL_MINUTES = 5

# A Toniebox is considered offline after this many minutes of no last_seen update
TONIEBOX_ONLINE_TIMEOUT_MINUTES = 30

# Platform names
PLATFORM_MEDIA_PLAYER = "media_player"
PLATFORM_SENSOR = "sensor"
PLATFORM_BUTTON = "button"
PLATFORM_SELECT = "select"

# Attributes
ATTR_HOUSEHOLD_ID = "household_id"
ATTR_TONIE_ID = "tonie_id"
ATTR_CHAPTERS = "chapters"
ATTR_CHAPTER_COUNT = "chapter_count"
ATTR_IMAGE_URL = "image_url"

# Services
SERVICE_UPLOAD_AUDIO = "upload_audio"
SERVICE_REMOVE_CHAPTER = "remove_chapter"
SERVICE_CLEAR_CHAPTERS = "clear_chapters"
SERVICE_SORT_CHAPTERS = "sort_chapters"
SERVICE_REORDER_CHAPTERS = "reorder_chapters"
SERVICE_MOVE_CHAPTER = "move_chapter"

# Sort modes
SORT_BY_TITLE = "title"
SORT_BY_FILENAME = "filename"
SORT_BY_DATE = "date"
SORT_BY_RANDOM = "random"
SORT_OPTIONS = [SORT_BY_TITLE, SORT_BY_FILENAME, SORT_BY_DATE, SORT_BY_RANDOM]

# ── Shuffle-on-swap ────────────────────────────────────────────────────────────
# Local-only per-Creative-Tonie toggle: when the Tonie gets displaced on a box by
# a *different* Tonie, its chapters are shuffled (sort_by="random"). The switch
# state lives in a per-config-entry Store (no counterpart in the Tonie Cloud).
STORAGE_VERSION = 1
STORAGE_KEY_SHUFFLE = f"{DOMAIN}_shuffle"  # actual key gets the entry_id suffixed

# ICI (MQTT v5 real-time push)
ICI_HOST = "ici.tonie.cloud"
ICI_PORT = 443
ICI_TOPIC_BATTERY = "metrics/battery"
ICI_TOPIC_ONLINE = "online-state"
ICI_TOPIC_HEADPHONES = "metrics/headphones"
ICI_TOPIC_SETTINGS = "settings-applied"
# Verified against a live account: {"tonie": "<id>", "paused": bool, "chapter":
# int, "chapterUntilMs": <epoch ms>, "chapterDuration": <seconds>, "ended": bool,
# ...}. "tonie" is a flat ID string, not a nested object. An empty/None payload
# means the Tonie was removed from the box.
ICI_TOPIC_PLAYBACK = "playback/state"
# Live playback volume pushed by the box: {"level": N, "hardwarePercentage": P}
ICI_TOPIC_VOLUME = "volume/state"
# Box reply carrying the sleep-timer (stl) state:
#   {"stl": {"state": "on"|"off"|"completed", "duration": <s>, "until": <epoch>}}
ICI_TOPIC_BEDTIME = "app-reply/bedtime-state"
# {"tonie": "<id>"}: there is newer content for this Tonie. If it is the one
# playing, the box keeps the old content until playback is restarted.
ICI_TOPIC_FRESH = "fresh-tonies"
# Box settings that were just changed, as API field names: {"maxVolume": 50, ...}
ICI_TOPIC_CHANGED = "changed-properties"
# {"tone": "<key>"|null}: set while an alarm (or its preview) is sounding.
ICI_TOPIC_ALARM = "app-reply/alarm"

# ── ICI app-control commands (published by us / the official app) ──────────────
# Commands are published to: external/toniebox/{MAC}/app-control/{ICI_CMD_*}
ICI_CMD_PLAYBACK = "playback"      # {"action": "start"|"pause"|"restart"|"setPosition", ...}
ICI_CMD_VOLUME = "volume"          # {"level": N}
ICI_CMD_SLEEP_TIMER = "stl"        # {"state": "on"|"off", "duration": <seconds>}
# Put the box to sleep NOW (it goes offline). The app sends stl(duration=300)
# then sleep({}).
ICI_CMD_SLEEP_NOW = "sleep"        # {}
# {"tone": "<key>", "volume": N, "morningLight": bool}; {"tone": null} stops it
ICI_CMD_ALARM_PREVIEW = "alarm-preview"

# API field → coordinator key of the settings pushed via ICI_TOPIC_CHANGED
BOX_SETTINGS = {
    "name": "name",
    "lightringBrightness": "lightring_brightness",
    "bedtimeLightringBrightness": "bedtime_lightring_brightness",
    "bedtimeLightringColor": "bedtime_lightring_color",
    "bedtimeMaxVolume": "bedtime_max_volume",
    "bedtimeMaxHeadphoneVolume": "bedtime_max_headphone_volume",
    "skippingEnabled": "skipping_enabled",
    "skippingDirection": "skipping_direction",
    "scrubbingEnabled": "scrubbing_enabled",
    "maxVolume": "max_volume",
    "maxHeadphoneVolume": "max_headphone_volume",
    "language": "language",
    "timezone": "timezone",
    "ageMode": "age_mode",
    "offlineMode": "offline_mode",
}

# Alarm tone the official app preselects
DEFAULT_ALARM_TONE = "alarmLoop1.opus"
# The app previews at the alarm volume; the preview button has none, so play it safe.
ALARM_PREVIEW_VOLUME = 50

# Toniebox volume "level" scale used by app-control/volume, same range as the
# slider in the official app. The box can't be muted this way.
# Measured on a Toniebox 2: level 12 is 100 % and level 13 is silently ignored.
# The reported percentage is relative to the configured maximum volume:
#   level ->  % : 1->5, 2->8, 3->14, 4->22, 5->30, 6->40, 7->50, 8->60,
#                 9->70, 10->80, 11->90, 12->100
ICI_VOLUME_MIN_LEVEL = 1
ICI_VOLUME_MAX_LEVEL = 12
