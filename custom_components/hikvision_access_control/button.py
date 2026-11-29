"""Momentary door-opening commands."""
from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import AccessCoordinator
from .api import ApiError, AuthError
from .const import DOMAIN
from .entity_ids import door_entity_id


async def async_setup_entry(hass: HomeAssistant, entry, async_add_entities) -> None:
    coordinator: AccessCoordinator = hass.data[DOMAIN][entry.entry_id]
    async_add_entities([OpenDoorButton(coordinator, door) for door in coordinator.client.control_doors])


class OpenDoorButton(CoordinatorEntity[AccessCoordinator], ButtonEntity):
    _attr_has_entity_name = True
    _attr_icon = "mdi:door-open"

    def __init__(self, coordinator: AccessCoordinator, door: int) -> None:
        super().__init__(coordinator)
        self._door = door
        serial = coordinator.info.get("serialNumber") or coordinator.client.host
        self._attr_unique_id = f"{serial}_open_door_{door}"
        self._attr_device_info = coordinator.door_device_info(door)
        self.entity_id = door_entity_id(
            "button", coordinator.info.get("deviceName") or coordinator.client.host,
            coordinator.door_name(door), "apri")

    @property
    def name(self) -> str:
        english = self.coordinator.hass.config.language.startswith("en")
        if self._door in self.coordinator._door_device_ids:
            return "Open" if english else "Apri"
        name = self.coordinator.door_names.get(self._door) or f"{'Door' if english else 'Porta'} {self._door}"
        return f"{'Open' if english else 'Apri'} {name}"

    async def async_press(self) -> None:
        try:
            await self.coordinator.client.door_command(self._door, "open")
        except (ApiError, AuthError) as err:
            raise HomeAssistantError(f"Door {self._door}: {err}") from err
