"""Import/initialization smoke test for the official HA container image.

This runs inside the Home Assistant container, with no config entry, no network
and no device access. It verifies that the integration's real HA imports and
runtime adapter construction succeed against the pinned Core version. It does
not start a production instance or perform a device action.
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from homeassistant.const import __version__ as ha_version  # noqa: E402

from custom_components.nibbler import DOMAIN, async_setup  # noqa: E402
from custom_components.nibbler.runtime import NibblerRuntime  # noqa: E402
from custom_components.nibbler.schemas import normalize_settings  # noqa: E402


class _Services:
    def __init__(self) -> None:
        self.registered: set[tuple[str, str]] = set()

    def has_service(self, domain: str, service: str) -> bool:
        return (domain, service) in self.registered

    def async_register(self, domain, service, handler, schema=None, supports_response=None):
        self.registered.add((domain, service))


class _States:
    def get(self, entity_id: str) -> None:
        return None


class _Hass:
    def __init__(self) -> None:
        self.data: dict[str, dict[str, object]] = {}
        self.services = _Services()
        self.states = _States()


def main() -> None:
    hass = _Hass()
    settings = normalize_settings(
        {
            "name": "Container Smoke",
            "ollama_base_url": "http://ollama.invalid",
            "ollama_model": "smoke-model",
            "authorization_source": "label:label.smoke",
            "authorized_entity_ids": "light.smoke_light",
            "effects": "Forest, Aurora",
            "known_targets_json": (
                '{"Smoke Room": {"entity_id": "light.smoke_light", '
                '"friendly_name": "Smoke Light", "source": "configured", '
                '"original_text": "Smoke Room"}}'
            ),
        }
    )

    asyncio.run(async_setup(hass, {}))
    runtime = NibblerRuntime(hass, settings)
    assert DOMAIN in hass.data
    assert runtime.router.config.apply_disabled is True
    assert callable(runtime.router.config.entity_facts_provider)
    assert callable(runtime.router.config.area_entities_provider)
    assert callable(runtime.router.config.area_name_provider)
    assert callable(runtime.router.config.satellite_area_provider)
    print(f"container startup smoke ok: Home Assistant {ha_version}")


if __name__ == "__main__":
    main()
