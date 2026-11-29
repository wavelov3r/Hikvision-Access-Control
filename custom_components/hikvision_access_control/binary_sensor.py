"""Binary sensors: card readers and tamper.

The data format of these fields is ambiguous on the DS-K2604T (tamper always reads
"open", readers are numbered 1,3,5 out of 8). Entities are therefore created
disabled by default, except readers currently reported online, and expose the raw
value so they can be validated in the field.
"""
from __future__ import annotations

from homeassistant.components.binary_sensor import BinarySensorDeviceClass, BinarySensorEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import AccessCoordinator
from .const import DOMAIN
from .entity_ids import suggested_entity_id


async def async_setup_entry(hass: HomeAssistant, entry, async_add_entities) -> None:
    c: AccessCoordinator = hass.data[DOMAIN][entry.entry_id]
    online = set(c.data.get("cardReaderOnlineStatus", []))
    total = max(len(c.data.get("cardReaderVerifyMode", [])), max(online, default=0))
    ents: list[BinarySensorEntity] = [ReaderOnline(c, n, n in online) for n in range(1, total + 1)]
    if "hostAntiDismantleStatus" in c.data:
        ents.append(TamperSensor(c))
    async_add_entities(ents)


class _Base(CoordinatorEntity[AccessCoordinator], BinarySensorEntity):
    _attr_has_entity_name = True

    def __init__(self, c: AccessCoordinator, key: str):
        super().__init__(c)
        self._attr_unique_id = f"{c.info.get('serialNumber') or c.client.host}_{key}"
        self._attr_device_info = c.device_info
        self.entity_id = suggested_entity_id(
            "binary_sensor", c.info.get("deviceName") or c.client.host, key)


class ReaderOnline(_Base):
    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY

    def __init__(self, c: AccessCoordinator, no: int, enabled: bool):
        super().__init__(c, f"reader_{no}")
        self._no = no
        self._attr_translation_key = "reader_entry" if no % 2 else "reader_exit"
        self._attr_translation_placeholders = {"door": str((no + 1) // 2)}
        self._attr_entity_registry_enabled_default = enabled

    @property
    def is_on(self) -> bool:
        return self._no in self.coordinator.data.get("cardReaderOnlineStatus", [])

    @property
    def extra_state_attributes(self):
        return {"raw_online_list": self.coordinator.data.get("cardReaderOnlineStatus")}


class TamperSensor(_Base):
    _attr_device_class = BinarySensorDeviceClass.TAMPER
    _attr_translation_key = "tamper"
    _attr_entity_registry_enabled_default = False

    def __init__(self, c: AccessCoordinator):
        super().__init__(c, "tamper")

    @property
    def is_on(self) -> bool:
        return self.coordinator.data.get("hostAntiDismantleStatus") == "open"

    @property
    def extra_state_attributes(self):
        return {"raw": self.coordinator.data.get("hostAntiDismantleStatus"),
                "readers_raw": self.coordinator.data.get("cardReaderAntiDismantleStatus")}
