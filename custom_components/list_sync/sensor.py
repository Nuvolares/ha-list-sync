"""Status sensor: when the group last synced, and how it went."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import ListSyncConfigEntry
from .entity import ListSyncEntity
from .reconcile import NEEDS_ACTION


async def async_setup_entry(
    hass: HomeAssistant, entry: ListSyncConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    """Add the status sensor."""
    async_add_entities([LastSyncSensor(entry)])


class LastSyncSensor(ListSyncEntity, SensorEntity):
    """The time of the last sync pass; its attributes say what happened."""

    _attr_translation_key = "last_sync"
    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _attr_icon = "mdi:sync"

    def __init__(self, entry: ListSyncConfigEntry) -> None:
        """Set up for one group."""
        super().__init__(entry, "last_sync")

    async def async_added_to_hass(self) -> None:
        """Update after every pass."""
        self.async_on_remove(
            async_dispatcher_connect(self.hass, self.signal, self._updated)
        )

    @callback
    def _updated(self) -> None:
        self.async_write_ha_state()

    @property
    def native_value(self) -> datetime | None:
        """When the last pass finished."""
        return self.engine.last_sync

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """How the last pass went."""
        e = self.engine
        live = [r for r in e.records if not r.get("tomb")]
        return {
            "ok": e.last_error is None,
            "last_error": e.last_error,
            "writes_last_pass": e.last_writes,
            "linked_items": len(live),
            "open_items": sum(1 for r in live if r["status"] == NEEDS_ACTION),
            "main_list": e.main,
            "lists": e.modes,
            "unreadable": e.unreadable,
            "suspect": e.suspect,
        }
