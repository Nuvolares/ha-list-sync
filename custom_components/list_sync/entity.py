"""Shared base for a group's entities: one device per group."""

from __future__ import annotations

from typing import TYPE_CHECKING

from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity import Entity

from .const import DOMAIN, NAME, VERSION, signal_updated

if TYPE_CHECKING:
    from . import ListSyncConfigEntry


class ListSyncEntity(Entity):
    """An entity of one group."""

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, entry: ListSyncConfigEntry, key: str) -> None:
        """Attach to the group's device."""
        self.engine = entry.runtime_data
        self.signal = signal_updated(entry.entry_id)
        self._attr_unique_id = f"{entry.entry_id}_{key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name=entry.title,
            manufacturer=NAME,
            model="List group",
            sw_version=VERSION,
            entry_type=DeviceEntryType.SERVICE,
        )
