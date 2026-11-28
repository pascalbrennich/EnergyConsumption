"""Constants for the NILM integration."""
from __future__ import annotations

DOMAIN = "nilm"
VERSION = "0.1.0"

CONF_SOURCE = "source_entity"
CONF_ADD = "add_entities"
CONF_SUBTRACT = "subtract_entities"
CONF_SAMPLE_INTERVAL = "sample_interval"
CONF_MIN_DELTA = "min_delta"
CONF_STABLE_SAMPLES = "stable_samples"
CONF_MIN_OCCURRENCES = "min_occurrences"
CONF_MATCH_WINDOW = "match_window"
CONF_TOLERANCE = "tolerance_percent"

DEFAULTS = {
    CONF_ADD: [],
    CONF_SUBTRACT: [],
    CONF_SAMPLE_INTERVAL: 1,
    CONF_MIN_DELTA: 60,
    CONF_STABLE_SAMPLES: 3,
    CONF_MIN_OCCURRENCES: 3,
    CONF_MATCH_WINDOW: 10,
    CONF_TOLERANCE: 8,
}

STORAGE_VERSION = 1
SAVE_INTERVAL_MIN = 5

PANEL_URL = "nilm"
PANEL_COMPONENT = "nilm-panel"
STATIC_URL = "/nilm_static"


def signal_update(entry_id: str) -> str:
    return f"{DOMAIN}_update_{entry_id}"


def signal_new_appliance(entry_id: str) -> str:
    return f"{DOMAIN}_new_appliance_{entry_id}"
