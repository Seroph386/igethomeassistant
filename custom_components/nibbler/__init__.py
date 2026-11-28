"""The Nibbler local conversation integration foundation.

Home Assistant imports are deliberately kept inside the lifecycle functions so
the portable core package can be imported by the offline harness without a Home
Assistant installation. This module does not install or configure the
integration in an existing Home Assistant instance by itself.
"""

from __future__ import annotations

from typing import Any

from .const import DOMAIN
from .schemas import effective_settings

PLATFORMS = ("conversation",)


async def async_setup(hass: Any, config: dict[str, Any]) -> bool:
    """Set up domain-level state and the structured outcome action."""

    hass.data.setdefault(DOMAIN, {})
    if not hass.services.has_service(DOMAIN, "record_outcome"):
        from .service import async_register_record_outcome

        async_register_record_outcome(hass)
    return True


async def async_setup_entry(hass: Any, entry: Any) -> bool:
    """Set one config entry's runtime and conversation platform."""

    from .runtime import NibblerRuntime

    settings = effective_settings(entry.data, entry.options)
    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = NibblerRuntime(hass, settings)
    try:
        await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    except BaseException:
        hass.data[DOMAIN].pop(entry.entry_id, None)
        raise
    entry.async_on_unload(entry.add_update_listener(async_reload_entry))
    return True


async def async_unload_entry(hass: Any, entry: Any) -> bool:
    """Unload the conversation platform and drop in-memory runtime state."""

    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded:
        hass.data.get(DOMAIN, {}).pop(entry.entry_id, None)
    return unloaded


async def async_reload_entry(hass: Any, entry: Any) -> None:
    """Apply option changes through a clean config-entry reload."""

    await hass.config_entries.async_reload(entry.entry_id)
