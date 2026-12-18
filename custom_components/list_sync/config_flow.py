"""
Add a group: give it a name, pick the main list, the lists synced both ways
and the lists only read from. Configure changes the lists later (not the main
list: that is what the group is).
"""

from __future__ import annotations

from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigEntry, ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.const import CONF_NAME
from homeassistant.core import callback
from homeassistant.helpers import selector

from .const import (
    CONF_INTERVAL,
    CONF_MAIN,
    CONF_PULL,
    CONF_SKIP,
    CONF_TICK_BACK,
    CONF_TWO_WAY,
    DEFAULT_INTERVAL_S,
    DEFAULT_SKIP,
    DOMAIN,
    MIN_INTERVAL_S,
)

ONE_LIST = selector.EntitySelector(selector.EntitySelectorConfig(domain="todo"))
LISTS = selector.EntitySelector(selector.EntitySelectorConfig(domain="todo", multiple=True))
SECONDS = selector.NumberSelector(
    selector.NumberSelectorConfig(
        min=MIN_INTERVAL_S,
        max=3600,
        step=5,
        unit_of_measurement="s",
        mode=selector.NumberSelectorMode.BOX,
    )
)


def _check(main: str, two_way: list[str], pull: list[str], tick: list[str] | None = None) -> str | None:
    """Return an error key, or None when the lists make a valid group."""
    if set(tick or []) - set(pull):
        return "tick_not_read_only"
    if main in two_way or main in pull:
        return "main_in_members"
    if set(two_way) & set(pull):
        return "both_modes"
    if not two_way and not pull:
        return "no_members"
    return None


def _lists_schema(defaults: dict[str, Any]) -> dict[Any, Any]:
    return {
        vol.Optional(CONF_TWO_WAY, default=defaults.get(CONF_TWO_WAY, [])): LISTS,
        vol.Optional(CONF_PULL, default=defaults.get(CONF_PULL, [])): LISTS,
        vol.Optional(CONF_TICK_BACK, default=defaults.get(CONF_TICK_BACK, [])): LISTS,
        vol.Optional(CONF_SKIP, default=defaults.get(CONF_SKIP, DEFAULT_SKIP)): str,
        vol.Optional(
            CONF_INTERVAL, default=defaults.get(CONF_INTERVAL, DEFAULT_INTERVAL_S)
        ): SECONDS,
    }


class ListSyncConfigFlow(ConfigFlow, domain=DOMAIN):
    """Add one group of lists."""

    VERSION = 1

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Name the group and pick its lists."""
        errors: dict[str, str] = {}
        if user_input is not None:
            main = user_input[CONF_MAIN]
            await self.async_set_unique_id(main)
            self._abort_if_unique_id_configured()
            taken = {
                e
                for entry in self._async_current_entries()
                for e in [entry.data[CONF_MAIN], *(entry.options or entry.data).get(CONF_TWO_WAY, [])]
            }
            err = _check(main, user_input.get(CONF_TWO_WAY, []), user_input.get(CONF_PULL, []), user_input.get(CONF_TICK_BACK))
            if err:
                errors["base"] = err
            elif main in taken or set(user_input.get(CONF_TWO_WAY, [])) & taken:
                errors["base"] = "in_other_group"
            else:
                return self.async_create_entry(
                    title=user_input[CONF_NAME],
                    data={**user_input, CONF_INTERVAL: int(user_input.get(CONF_INTERVAL, DEFAULT_INTERVAL_S))},
                )
        defaults = user_input or {}
        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_NAME, default=defaults.get(CONF_NAME, "")): str,
                    vol.Required(CONF_MAIN, default=defaults.get(CONF_MAIN, vol.UNDEFINED)): ONE_LIST,
                    **_lists_schema(defaults),
                }
            ),
            errors=errors,
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        """Change a group's lists later."""
        return ListSyncOptionsFlow()


class ListSyncOptionsFlow(OptionsFlow):
    """Change the lists synced with a group's main list."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Pick the lists again."""
        errors: dict[str, str] = {}
        current = {**self.config_entry.data, **self.config_entry.options}
        if user_input is not None:
            err = _check(
                current[CONF_MAIN], user_input.get(CONF_TWO_WAY, []), user_input.get(CONF_PULL, []),
                user_input.get(CONF_TICK_BACK),
            )
            if err:
                errors["base"] = err
            else:
                return self.async_create_entry(
                    data={**user_input, CONF_INTERVAL: int(user_input.get(CONF_INTERVAL, DEFAULT_INTERVAL_S))}
                )
        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema(_lists_schema(user_input or current)),
            errors=errors,
            description_placeholders={"main": current[CONF_MAIN]},
        )
