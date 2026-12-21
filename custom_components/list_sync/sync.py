"""
The sync engine: reads every list of a group, asks reconcile.plan what to do,
makes the writes through the to-do actions and remembers what it saw.

Each group keeps its links in .storage/list_sync.<entry id>.
"""

from __future__ import annotations

import asyncio
import logging
import time
from datetime import datetime, timedelta
from typing import Any

from homeassistant.components.todo import TodoListEntityFeature
from homeassistant.const import ATTR_SUPPORTED_FEATURES, STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import CALLBACK_TYPE, Event, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.event import (
    async_call_later,
    async_track_state_change_event,
    async_track_time_interval,
)
from homeassistant.helpers.storage import Store
from homeassistant.loader import async_get_integration
from homeassistant.util import dt as dt_util

from .const import (
    CALL_TIMEOUT_S,
    CONF_INTERVAL,
    CONF_MAIN,
    CONF_PULL,
    CONF_SKIP,
    CONF_TICK_BACK,
    CONF_TWO_WAY,
    DEBOUNCE_S,
    DEFAULT_SKIP,
    DEFAULT_INTERVAL_S,
    DOMAIN,
    SUSPECT_PASSES,
    signal_updated,
)
from .reconcile import BOTH, MAIN, PULL, Item, Op, finished_recipes, merge_same_name, norm, plan, recipes_removed

_LOGGER = logging.getLogger(__name__)
# Short names people know, for integrations whose own name says more than needed.
SOURCE_NAMES = {
    "alexa_devices": "Alexa",
    "local_todo": "Home Assistant",
    "shopping_list": "Home Assistant",
    "google_tasks": "Google Tasks",
    "microsoft_todo": "Microsoft To Do",
}
STORE_VERSION = 1


def group_modes(conf: dict[str, Any]) -> dict[str, str]:
    """Map every list of a group to how it is synced, the main list first."""
    modes = {conf[CONF_MAIN]: MAIN}
    for e in conf.get(CONF_TWO_WAY) or []:
        modes.setdefault(e, BOTH)
    for e in conf.get(CONF_PULL) or []:
        modes.setdefault(e, PULL)
    return modes


class ListSync:
    """Keeps one group of lists in step."""

    def __init__(self, hass: HomeAssistant, entry_id: str, conf: dict[str, Any]) -> None:
        """Set up the engine for one group; nothing runs until async_start."""
        self.hass = hass
        self.entry_id = entry_id
        self.modes = group_modes(conf)
        self.interval = int(conf.get(CONF_INTERVAL) or DEFAULT_INTERVAL_S)
        self.tick_back = set(conf.get(CONF_TICK_BACK) or []) & {e for e, m in self.modes.items() if m == PULL}
        # read-only lists: the real lines behind each merged item {entity: {merged uid: [(uid, status)]}}
        self._lines: dict[str, dict[str, list[tuple[str, str]]]] = {}
        self.skip = {norm(s) for s in str(conf.get(CONF_SKIP, DEFAULT_SKIP)).split(",") if s.strip()}
        self.store: Store[dict[str, Any]] = Store(hass, STORE_VERSION, f"{DOMAIN}.{entry_id}")
        self.records: list[dict[str, Any]] = []
        self.lock = asyncio.Lock()
        self.suspect_runs: dict[str, int] = {}
        self._unsubs: list[CALLBACK_TYPE] = []
        self._debounce: CALLBACK_TYPE | None = None
        self._again = False
        # Shown by the status sensor.
        self.last_sync: datetime | None = None
        self.last_error: str | None = None
        self.last_writes = 0
        self.unreadable: list[str] = []
        self.suspect: list[str] = []
        # per list: how many items it showed last pass (None = could not be read)
        self.counts: dict[str, tuple[int, int] | None] = {}
        self.labels: dict[str, str] = {}
        # Cookidoo: amount per recipe for each ingredient name, refreshed when its list changes
        self._recipes: dict[str, tuple[frozenset[str], float, dict[str, str]]] = {}
        # Cookidoo: the recipes on its shopping list [(id, [ingredient names])], to clear finished ones
        self._recipe_lists: dict[str, list[tuple[str, list[str]]]] = {}
        # Cookidoo: ingredient names whose recipe just left its list (gone on purpose, not an outage)
        self._explained: dict[str, set[str]] = {}

    @property
    def main(self) -> str:
        """The main list's entity id."""
        return next(e for e, m in self.modes.items() if m == MAIN)

    async def async_load(self) -> None:
        """Read the links saved last time."""
        data = await self.store.async_load() or {}
        self.records = data.get("records", [])

    async def async_labels(self) -> dict[str, str]:
        """Name each list's source for people: 'Alexa', 'Cookidoo'."""
        reg = er.async_get(self.hass)
        out = {}
        for entity_id in self.modes:
            entry = reg.async_get(entity_id)
            platform = entry.platform if entry else None
            name = SOURCE_NAMES.get(platform or "")
            if not name and platform:
                try:
                    name = (await async_get_integration(self.hass, platform)).name
                except Exception:  # noqa: BLE001 - a name is only a nicety
                    name = None
            state = self.hass.states.get(entity_id)
            out[entity_id] = name or (state.name if state else entity_id)
        self.labels = out
        return out

    async def async_start(self) -> None:
        """Sync on every list change and on a timer, and once now."""
        self._unsubs.append(
            async_track_state_change_event(self.hass, list(self.modes), self._on_change)
        )
        self._unsubs.append(
            async_track_time_interval(
                self.hass, self._on_timer, timedelta(seconds=self.interval), name=f"{DOMAIN} sync"
            )
        )
        self.schedule(1)

    @callback
    def async_stop(self) -> None:
        """Stop listening."""
        for unsub in self._unsubs:
            unsub()
        self._unsubs.clear()
        if self._debounce:
            self._debounce()
            self._debounce = None

    @callback
    def _on_change(self, event: Event) -> None:
        self.schedule(DEBOUNCE_S)

    @callback
    def _on_timer(self, _now: datetime) -> None:
        self.schedule(0)

    @callback
    def schedule(self, delay: float) -> None:
        """Run a pass after `delay` seconds; a pending one is moved, not doubled."""
        if self._debounce:
            self._debounce()

        @callback
        def _fire(_now: datetime) -> None:
            self._debounce = None
            self.hass.async_create_background_task(self.async_sync(), f"{DOMAIN} sync")

        self._debounce = async_call_later(self.hass, delay, _fire)

    async def async_sync(self) -> None:
        """One pass; a change during a pass gets a pass of its own after it."""
        if self.lock.locked():
            self._again = True
            return
        async with self.lock:
            try:
                await self._sync_once()
                self.last_error = None
            except Exception as err:
                _LOGGER.exception("List sync failed")
                self.last_error = str(err) or type(err).__name__
            self.last_sync = dt_util.utcnow()
            async_dispatcher_send(self.hass, signal_updated(self.entry_id))
        if self._again:
            self._again = False
            self.schedule(DEBOUNCE_S)

    async def _sync_once(self) -> None:
        current: dict[str, list[Item]] = {}
        unreadable = []
        for entity_id in self.modes:
            items = await self._read(entity_id)
            if items is None:
                unreadable.append(entity_id)
            elif self.modes[entity_id] == PULL:
                # one item per name, amounts joined (per recipe where known); skipped names left out
                details = await self._recipe_details(entity_id, items)
                current[entity_id] = merge_same_name(items, self.skip, details)
                lines: dict[str, list[tuple[str, str]]] = {}
                for i in items:
                    lines.setdefault(f"name:{norm(i.summary)}", []).append((i.uid, i.status))
                self._lines[entity_id] = lines
            else:
                current[entity_id] = items
        self.unreadable = unreadable
        self.counts = {
            e: (len(current[e]), sum(1 for i in current[e] if i.status == "needs_action")) if e in current else None
            for e in self.modes
        }
        if not self.labels:
            await self.async_labels()
        if self.main not in current:
            return  # nothing to sync into or out of

        trusted = {e for e, n in self.suspect_runs.items() if n >= SUSPECT_PASSES}
        explained, self._explained = self._explained, {}  # only for the pass that saw the recipe go
        result = plan(
            self.modes,
            current,
            self.records,
            time.time(),
            trusted=trusted,
            labels=self.labels,
            tick_back=self.tick_back,
            explained=explained,
        )
        self.suspect = result.suspect
        for e in list(self.suspect_runs):
            if e not in result.suspect:
                del self.suspect_runs[e]
        for e in result.suspect:
            self.suspect_runs[e] = self.suspect_runs.get(e, 0) + 1
            _LOGGER.warning(
                "%s suddenly lost most of its items; leaving it alone (pass %s of %s)",
                e,
                self.suspect_runs[e],
                SUSPECT_PASSES,
            )

        self.records = result.records
        await self.store.async_save({"records": self.records})
        writes = 0
        errors = []
        ticked: set[str] = set()  # read-only lists ticked this pass: judged again next pass, with fresh lines
        for op in result.ops:
            pull = self.modes.get(op.entity) == PULL
            if pull and not (op.entity in self.tick_back and op.kind == "update" and op.status and not op.rename):
                continue  # read-only lists are never written, except ticking off where allowed
            try:
                if pull:
                    ticked.add(op.entity)
                await (self._tick_lines(op) if pull else self._write(op))
                writes += 1
            except (HomeAssistantError, TimeoutError, ValueError) as err:
                _LOGGER.warning("Could not %s on %s: %s", op.kind, op.entity, err)
                errors.append(f"{op.kind} on {op.entity}: {err}")
                if op.kind == "add":
                    self._forget_pending(op)
        try:
            writes += await self._clear_finished(skip=ticked)
        except (HomeAssistantError, TimeoutError, ValueError, AttributeError) as err:
            _LOGGER.warning("Could not clear finished recipes from Cookidoo: %s", err)
            errors.append(f"clearing finished recipes: {err}")
        self.last_writes = writes
        if errors:
            await self.store.async_save({"records": self.records})
            raise HomeAssistantError("; ".join(errors[:3]))

    async def _tick_lines(self, op: Op) -> None:
        """Tick off (or reopen) every line of a merged item on a read-only list. Status only."""
        for uid, status in self._lines.get(op.entity, {}).get(op.uid or "", []):
            if status != op.status:
                async with asyncio.timeout(CALL_TIMEOUT_S):
                    await self.hass.services.async_call(
                        "todo", "update_item", {"entity_id": op.entity, "item": uid, "status": op.status}, blocking=True
                    )

    async def _clear_finished(self, skip: set[str]) -> int:
        """
        Cookidoo keeps a recipe on its shopping list after all of it was bought.
        On lists that get ticked off from here, a recipe whose items are all done
        is taken off Cookidoo's shopping list (its done items then leave the main list too).
        """
        cleared = 0
        for entity_id in self.tick_back - skip:
            done = finished_recipes(self._recipe_lists.get(entity_id, []), self._lines.get(entity_id, {}), self.skip)
            if not done:
                continue
            cfg = self._cookidoo_entry(entity_id)
            if cfg is None:
                continue
            async with asyncio.timeout(CALL_TIMEOUT_S):
                await cfg.runtime_data.cookidoo.remove_ingredient_items_for_recipes(done)
            _LOGGER.info("Took %s finished recipe(s) off %s", len(done), entity_id)
            cleared += len(done)
            self._recipes.pop(entity_id, None)
            self._recipe_lists.pop(entity_id, None)
            coord = cfg.runtime_data
            if hasattr(coord, "async_request_refresh"):
                self.hass.async_create_task(coord.async_request_refresh())
        return cleared

    def _cookidoo_entry(self, entity_id: str) -> Any:
        """The Cookidoo config entry behind a Cookidoo shopping list, or None."""
        ent = er.async_get(self.hass).async_get(entity_id)
        if not ent or ent.platform != "cookidoo" or not (ent.unique_id or "").endswith("ingredients"):
            return None
        cfg = self.hass.config_entries.async_get_entry(ent.config_entry_id or "")
        return cfg if cfg is not None and getattr(cfg, "runtime_data", None) is not None else None

    def _forget_pending(self, op: Op) -> None:
        """A failed add is tried again next pass instead of after the retry window."""
        for r in self.records:
            if r["id"] == op.record:
                r.get("pending", {}).pop(op.entity, None)

    async def _read(self, entity_id: str) -> list[Item] | None:
        state = self.hass.states.get(entity_id)
        if state is None or state.state in (STATE_UNAVAILABLE, STATE_UNKNOWN):
            return None
        try:
            async with asyncio.timeout(CALL_TIMEOUT_S):
                resp = await self.hass.services.async_call(
                    "todo",
                    "get_items",
                    {"entity_id": entity_id},
                    blocking=True,
                    return_response=True,
                )
        except (HomeAssistantError, TimeoutError) as err:
            _LOGGER.debug("Could not read %s: %s", entity_id, err)
            return None
        raw = (resp or {}).get(entity_id, {}).get("items")
        if raw is None:
            return None
        return [Item.from_service(i) for i in raw if i.get("uid")]

    async def _recipe_details(self, entity_id: str, items: list[Item]) -> dict[str, str]:
        """
        For a Cookidoo shopping list: '3 for [Pasta](link) + 2 for [Soup](link)' per ingredient name.

        Read through the Cookidoo integration's own login, read only. Fetched again
        when the list's lines change, or after 30 minutes. Any other list, or any
        problem: no details, and the plain amounts are used.
        """
        reg = er.async_get(self.hass)
        ent = reg.async_get(entity_id)
        if not ent or ent.platform != "cookidoo" or not (ent.unique_id or "").endswith("ingredients"):
            return {}
        uids = frozenset(i.uid for i in items)
        cached = self._recipes.get(entity_id)
        if cached and cached[0] == uids and time.time() - cached[1] < 1800:
            return cached[2]
        details: dict[str, str] = {}
        try:
            cfg = self.hass.config_entries.async_get_entry(ent.config_entry_id or "")
            client = cfg.runtime_data.cookidoo  # the integration's logged-in client
            async with asyncio.timeout(CALL_TIMEOUT_S):
                recipes = await client.get_shopping_list_recipes()
            per_name: dict[str, list[str]] = {}
            before = self._recipe_lists.get(entity_id)
            self._recipe_lists[entity_id] = [
                (str(recipe.id), [ing.name for ing in recipe.ingredients]) for recipe in recipes
            ]
            if before is not None:
                self._explained[entity_id] = recipes_removed(before, self._recipe_lists[entity_id])
            for recipe in recipes:
                url = getattr(recipe, "url", None)
                link = f"[{recipe.name}]({url})" if url else recipe.name
                for ing in recipe.ingredients:
                    amount = (ing.description or "").strip()
                    per_name.setdefault(norm(ing.name), []).append(f"{amount} for {link}" if amount else f"for {link}")
            details = {k: " + ".join(v) for k, v in per_name.items()}
        except Exception as err:  # noqa: BLE001 - recipe names are a nicety, the sync goes on
            _LOGGER.debug("No recipe details from %s: %s", entity_id, err)
            self._recipe_lists.pop(entity_id, None)  # unsure what is on it: clear nothing
        self._recipes[entity_id] = (uids, time.time(), details)
        return details

    def _supports(self, entity_id: str, feature: TodoListEntityFeature) -> bool:
        state = self.hass.states.get(entity_id)
        return bool(state and int(state.attributes.get(ATTR_SUPPORTED_FEATURES, 0)) & feature)

    async def _write(self, op: Op) -> None:
        data: dict[str, Any] = {"entity_id": op.entity}
        desc_ok = self._supports(op.entity, TodoListEntityFeature.SET_DESCRIPTION_ON_ITEM)
        if op.kind == "add":
            data["item"] = op.summary
            if op.description and desc_ok:
                data["description"] = op.description
            service = "add_item"
        elif op.kind == "update":
            data["item"] = op.uid
            if op.rename and op.summary:
                data["rename"] = op.summary
            if op.status:
                data["status"] = op.status
            if op.description is not None and desc_ok:
                data["description"] = op.description  # "" clears a note we wrote
            if len(data) == 2:
                return  # nothing this list can take
            service = "update_item"
        else:
            data["item"] = op.uids
            service = "remove_item"
        _LOGGER.debug("%s %s", service, data)
        async with asyncio.timeout(CALL_TIMEOUT_S):
            await self.hass.services.async_call("todo", service, data, blocking=True)

    async def async_remove_store(self) -> None:
        """Forget the links (the group was deleted)."""
        await self.store.async_remove()
