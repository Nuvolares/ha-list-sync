"""Constants for List Sync."""

from __future__ import annotations

from homeassistant.const import Platform

DOMAIN = "list_sync"
NAME = "List Sync"
VERSION = "0.4.1"

CONF_MAIN = "main"
CONF_TWO_WAY = "two_way"
CONF_PULL = "pull_only"
CONF_INTERVAL = "interval"
CONF_SKIP = "skip"
CONF_TICK_BACK = "tick_back"

DEFAULT_SKIP = "water"

DEFAULT_INTERVAL_S = 60
MIN_INTERVAL_S = 15
# Wait this long after a list changes before syncing, so a burst is one pass.
DEBOUNCE_S = 3
# A list that looks emptied is believed after it looks that way this many passes.
SUSPECT_PASSES = 3
CALL_TIMEOUT_S = 30

PLATFORMS = [Platform.SENSOR, Platform.BUTTON]


def signal_updated(entry_id: str) -> str:
    """Dispatcher signal sent after every sync pass of one group."""
    return f"{DOMAIN}_updated_{entry_id}"
