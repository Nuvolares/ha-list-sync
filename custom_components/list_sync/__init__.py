"""
List Sync: one Home Assistant to-do list is the main list, and other lists are
kept in step with it.

Each group (one config entry) has a main list, lists synced both ways (say an
Alexa, Google or Microsoft list) and lists only read from (say Cookidoo). Swap
a voice assistant by changing the group's lists; the main list stays.

Entities per group: a status sensor and a "Sync now" button.
"""

from __future__ import annotations

from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.start import async_at_started

from .const import DOMAIN, PLATFORMS
from .sync import ListSync

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

type ListSyncConfigEntry = ConfigEntry[ListSync]


def entry_conf(entry: ConfigEntry) -> dict[str, Any]:
    """The group's settings: setup values, overridden by later options."""
    return {**entry.data, **entry.options}


async def async_setup_entry(hass: HomeAssistant, entry: ListSyncConfigEntry) -> bool:
    """Load the links and start syncing once Home Assistant has started."""
    engine = ListSync(hass, entry.entry_id, entry_conf(entry))
    await engine.async_load()
    entry.runtime_data = engine
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    async def _start(_hass: HomeAssistant) -> None:
        await engine.async_start()

    entry.async_on_unload(async_at_started(hass, _start))
    entry.async_on_unload(engine.async_stop)
    entry.async_on_unload(entry.add_update_listener(_reload))
    return True


async def _reload(hass: HomeAssistant, entry: ConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: ListSyncConfigEntry) -> bool:
    """Stop syncing."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Forget the group's links; the lists and their items are left as they are."""
    await ListSync(hass, entry.entry_id, entry_conf(entry)).async_remove_store()
