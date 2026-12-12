"""One source per room: choosing a source switches the room's other sources off.

The source switches stay available for mixing. While none or several sources are on, the select has no
current option; `sources_on` always lists what is on.
"""
from __future__ import annotations

from typing import Any

from homeassistant.components.select import SelectEntity
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import MultiroomConfigEntry
from .clearone import ClearOneError
from .entity import RoomEntity


async def async_setup_entry(hass: HomeAssistant, entry: MultiroomConfigEntry, add: AddEntitiesCallback) -> None:
    device = entry.runtime_data
    add(RoomSourceSelect(entry, device, room) for room in device.rooms)


class RoomSourceSelect(RoomEntity, SelectEntity):
    _attr_translation_key = "source"
    _attr_icon = "mdi:import"

    def __init__(self, entry, device, room) -> None:
        super().__init__(entry, device, room, "source")
        self._ids = {s["name"]: s["id"] for s in device.sources if s["feeds"].get(room["unit"])}
        self._attr_options = list(self._ids)

    @property
    def _on(self) -> list[str]:
        return [m["name"] for m in self.room["mix"] if m["on"]]

    @property
    def current_option(self) -> str | None:
        on = self._on
        return on[0] if len(on) == 1 else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {"sources_on": self._on}

    async def async_select_option(self, option: str) -> None:
        try:
            await self.device.select_room_source(self.room_id, self._ids[option])
        except ClearOneError as err:
            raise HomeAssistantError(str(err)) from err
