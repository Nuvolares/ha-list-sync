"""
Sensors of a group, on its device page:

- Last sync: when the group last synced and whether it went well.
- One sensor per connected list: what the list does in the group (main list,
  synced both ways, read only), whether it can be read, and its item counts.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import ListSyncConfigEntry
from .entity import ListSyncEntity
from .reconcile import BOTH, MAIN, NEEDS_ACTION, PULL

ROLE = {MAIN: "main", BOTH: "two_way", PULL: "read_only"}
ROLE_ICON = {MAIN: "mdi:home-outline", BOTH: "mdi:swap-horizontal", PULL: "mdi:arrow-right-bold-outline"}


async def async_setup_entry(
    hass: HomeAssistant, entry: ListSyncConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    """Add the status sensor and one sensor per connected list."""
    engine = entry.runtime_data
    labels = await engine.async_labels()
    entities: list[SensorEntity] = [LastSyncSensor(entry)]
    entities += [
        ConnectedListSensor(entry, e, labels.get(e, e), _list_name(hass, e, labels, engine.modes))
        for e in engine.modes
    ]
    async_add_entities(entities)


def _list_name(hass: HomeAssistant, entity_id: str, labels: dict[str, str], modes: dict[str, str]) -> str:
    """'Alexa', or 'Cookidoo: Shopping list' when a source has several lists in the group."""
    label = labels.get(entity_id, entity_id)
    if sum(1 for e in modes if labels.get(e) == label) == 1:
        return label
    # The list's own name; the source may not have loaded yet, so fall back to the
    # registry, then to the entity id ("kitchen_cookidoo_shopping_list" -> "Shopping list").
    state = hass.states.get(entity_id)
    entry = er.async_get(hass).async_get(entity_id)
    own = (state.name if state else None) or (entry and (entry.name or entry.original_name)) or ""
    if not own:
        obj = entity_id.split(".", 1)[1]
        key = label.casefold().replace(" ", "_") + "_"
        own = (obj.split(key, 1)[1] if key in obj else obj).replace("_", " ").capitalize()
    if own.casefold().startswith(label.casefold()):
        own = own[len(label):].strip(" :-") or own
    return f"{label}: {own}"


class _Updating(ListSyncEntity, SensorEntity):
    async def async_added_to_hass(self) -> None:
        """Update after every pass."""
        self.async_on_remove(async_dispatcher_connect(self.hass, self.signal, self._updated))

    @callback
    def _updated(self) -> None:
        self.async_write_ha_state()


class LastSyncSensor(_Updating):
    """The time of the last sync pass; its attributes say what happened."""

    _attr_translation_key = "last_sync"
    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _attr_icon = "mdi:sync"

    def __init__(self, entry: ListSyncConfigEntry) -> None:
        """Set up for one group."""
        super().__init__(entry, "last_sync")

    @property
    def native_value(self) -> datetime | None:
        """When the last pass finished."""
        return self.engine.last_sync

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """How the last pass went, in words."""
        e = self.engine
        live = [r for r in e.records if not r.get("tomb")]
        return {
            "result": "OK" if e.last_error is None else f"Problem: {e.last_error}",
            "changes_made": e.last_writes,
            "items_kept_in_sync": len(live),
            "open_items": sum(1 for r in live if r["status"] == NEEDS_ACTION),
            "cannot_be_read": [e.labels.get(x, x) for x in e.unreadable],
            "left_alone_suddenly_emptied": [e.labels.get(x, x) for x in e.suspect],
        }


class ConnectedListSensor(_Updating):
    """One list of the group: its role, and how it looked last pass."""

    _attr_translation_key = "connected_list"
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = ["main", "two_way", "read_only"]

    def __init__(self, entry: ListSyncConfigEntry, entity_id: str, label: str, name: str) -> None:
        """Set up for one list of the group."""
        super().__init__(entry, f"list_{entity_id}")
        self.list_entity = entity_id
        self.mode = self.engine.modes[entity_id]
        self._label = label
        self._attr_name = name
        self._attr_icon = ROLE_ICON[self.mode]

    @property
    def native_value(self) -> str:
        """What the list does in the group."""
        return ROLE[self.mode]

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Whether the list could be read, and its items."""
        counts = self.engine.counts.get(self.list_entity)
        return {
            "list": self.list_entity,
            "source": self._label,
            "connection": "Not checked yet" if self.list_entity not in self.engine.counts
            else ("Connected" if counts is not None else "Cannot be read right now"),
            "items": counts[0] if counts else None,
            "open_items": counts[1] if counts else None,
            "what_happens": {
                MAIN: "Holds every item. Shown in Home Assistant and Family Calendar.",
                BOTH: "Gets every change from the main list and sends its own changes back.",
                PULL: "Its items are copied in. Items ticked off on the main list are ticked off here too, and a recipe whose items are all ticked off is taken off this list; nothing else is written to it."
                if self.list_entity in self.engine.tick_back
                else "Its items are copied in. Nothing is ever written to it.",
            }[self.mode],
        }
