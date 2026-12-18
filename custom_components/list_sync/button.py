"""Sync now button."""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import ListSyncConfigEntry
from .entity import ListSyncEntity


async def async_setup_entry(
    hass: HomeAssistant, entry: ListSyncConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    """Add the button."""
    async_add_entities([SyncNowButton(entry)])


class SyncNowButton(ListSyncEntity, ButtonEntity):
    """Sync the group right away."""

    _attr_translation_key = "sync_now"
    _attr_icon = "mdi:sync"

    def __init__(self, entry: ListSyncConfigEntry) -> None:
        """Set up for one group."""
        super().__init__(entry, "sync_now")

    async def async_press(self) -> None:
        """Run a pass now."""
        await self.engine.async_sync()
