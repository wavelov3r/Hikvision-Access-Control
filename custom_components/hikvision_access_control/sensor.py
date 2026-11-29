"""Sensors: last event, enrolled cards/users, door status."""
from __future__ import annotations

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import HomeAssistant
from homeassistant.helpers.restore_state import ExtraStoredData, RestoreEntity
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import AccessCoordinator
from .const import CARD_DESCRIPTIONS, CONF_SHOW_CARD_DESCRIPTION, DEFAULT_SHOW_CARD_DESCRIPTION, DOMAIN, DOOR_STATUS
from .entity_ids import door_entity_id, suggested_entity_id


async def async_setup_entry(hass: HomeAssistant, entry, async_add_entities) -> None:
    c: AccessCoordinator = hass.data[DOMAIN][entry.entry_id]
    ents: list[SensorEntity] = [LastEventSensor(c), LastEventTimeSensor(c), LastDoorSensor(c),
                                CardCountSensor(c), UserCountSensor(c)]
    ents += [AuthenticationSensor(c, key) for key in _AUTH_SENSORS]
    if len(c.door_numbers) > 1:
        for door in sorted(c.door_numbers):
            ents.append(LastEventSensor(c, door))
            ents.append(LastEventTimeSensor(c, door))
            ents += [AuthenticationSensor(c, key, door) for key in _AUTH_SENSORS]
    ents += [DoorStatusSensor(c, i) for i in range(len(c.data.get("doorStatus", [])))]
    async_add_entities(ents)


_LABELS = {
    "it": {
        "last_event": "Ultimo evento", "last_authentication": "Ultimo accesso",
        "last_access_user": "Ultimo utente", "last_input": "Ultimo input",
        "last_event_time": "Orario ultimo evento", "status": "Stato", "unknown_user": "Sconosciuto",
    },
    "en": {
        "last_event": "Last event", "last_authentication": "Last access",
        "last_access_user": "Last user", "last_input": "Last input",
        "last_event_time": "Last event time", "status": "Status", "unknown_user": "Unknown",
    },
}


def _label(c: AccessCoordinator, key: str) -> str:
    return _LABELS["en" if c.hass.config.language.startswith("en") else "it"][key]


def _door_name(c: AccessCoordinator, door: int) -> str:
    return c.door_name(door)


class _Base(CoordinatorEntity[AccessCoordinator], SensorEntity):
    _attr_has_entity_name = True
    _key = ""

    def __init__(self, c: AccessCoordinator, suffix: str = ""):
        super().__init__(c)
        serial = c.info.get("serialNumber") or c.client.host
        self._attr_unique_id = f"{serial}_{self._key}{suffix}"
        door = getattr(self, "_door", None)
        device_name = c.info.get("deviceName") or c.client.host
        self._attr_device_info = c.door_device_info(door) if door else c.device_info
        self.entity_id = (door_entity_id("sensor", device_name, c.door_name(door), self._key)
                          if door else suggested_entity_id("sensor", device_name, f"{self._key}{suffix}"))


_EVENT_ATTRIBUTES = {
    "device", "code", "type", "name", "description", "time", "display_name", "door_name",
    "major", "minor", "door", "card", "reader", "employee_no", "user", "verify_mode",
    "result", "config_entry_id", "card_description",
}


class _EventRestoreData(ExtraStoredData):
    def __init__(self, value, attributes):
        self.value = value
        self.attributes = attributes

    def as_dict(self):
        return {"value": self.value, "attributes": self.attributes}


class _RestoredEventSensor(_Base, RestoreEntity):
    _source = ""
    _door: int | None = None

    def __init__(self, c: AccessCoordinator, suffix: str = ""):
        super().__init__(c, suffix)
        self._restored_value = None
        self._restored_attributes = {}

    def _current(self):
        """Latest event for this sensor: global, or for its own door."""
        if self._door is None:
            return getattr(self.coordinator, self._source)
        return self.coordinator.door_events.get(self._door, {}).get(self._source)

    @property
    def name(self):
        if self._door is None:
            return super().name
        return _label(self.coordinator, self._key)

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        extra = await self.async_get_last_extra_data()
        if extra is not None:
            data = extra.as_dict()
            self._restored_value = data["value"]
            self._restored_attributes = data["attributes"]
            return
        state = await self.async_get_last_state()
        if state and state.state != STATE_UNAVAILABLE:
            if state.state != STATE_UNKNOWN:
                self._restored_value = state.state
            self._restored_attributes = {k: v for k, v in state.attributes.items() if k in _EVENT_ATTRIBUTES}

    @property
    def extra_restore_state_data(self):
        attributes = {k: v for k, v in self.extra_state_attributes.items() if k in _EVENT_ATTRIBUTES}
        return _EventRestoreData(self.native_value, attributes)


class LastEventSensor(_RestoredEventSensor):
    _key = "last_event"
    _source = "last_event"
    _attr_translation_key = "last_event"
    _attr_icon = "mdi:history"

    def __init__(self, c: AccessCoordinator, door: int | None = None):
        self._door = door
        super().__init__(c, f"_door_{door}" if door else "")

    @property
    def native_value(self):
        ev = self._current()
        if ev is None:
            if self._door is None or not self._restored_attributes.get("name"):
                return self._restored_value
            ev = self._restored_attributes
        label = ((ev.get("display_name") if self._door is None else None)
                 or ev.get("name") or ev.get("description") or ev.get("code") or "")
        identity = (ev.get("user") or ev.get("card")) if str(ev.get("major")) == "5" else None
        if identity:
            identity = str(identity)[:251]
            return f"{label[:252 - len(identity)]} - {identity}"
        return label

    @property
    def extra_state_attributes(self):
        ev = self._current()
        return {k: v for k, v in ev.items() if k != "raw"} if ev is not None else self._restored_attributes


class LastEventTimeSensor(_RestoredEventSensor):
    _key = "last_event_time"
    _source = "last_event"
    _attr_translation_key = "last_event_time"
    _attr_icon = "mdi:clock-outline"

    def __init__(self, c: AccessCoordinator, door: int | None = None):
        self._door = door
        super().__init__(c, f"_door_{door}" if door else "")

    @property
    def native_value(self):
        ev = self._current()
        if ev is None:
            return self._restored_value
        return str(ev["time"]).replace("T", " ", 1) if ev.get("time") else None

    @property
    def extra_state_attributes(self):
        ev = self._current()
        return {k: v for k, v in ev.items() if k != "raw"} if ev is not None else self._restored_attributes


class LastDoorSensor(_RestoredEventSensor):
    _key = "last_door"
    _attr_translation_key = "last_door"
    _attr_icon = "mdi:door-open"

    @property
    def native_value(self):
        ev = self.coordinator.last_door_event
        if ev is None:
            return self._restored_value
        return str(ev.get("door_name") or ev.get("door"))[:255]

    @property
    def extra_state_attributes(self):
        ev = self.coordinator.last_door_event
        return {k: v for k, v in ev.items() if k != "raw"} if ev is not None else self._restored_attributes


_AUTH_SENSORS = {
    "last_authentication": ("last_authentication", "result", "mdi:shield-key-outline"),
    "last_access_user": ("last_authentication", "user", "mdi:account-check"),
    "last_input": ("last_authentication", "card", "mdi:card-account-details-outline"),
}


class AuthenticationSensor(_RestoredEventSensor):
    def __init__(self, c: AccessCoordinator, key: str, door: int | None = None):
        self._key = key
        self._door = door
        self._attr_translation_key = key
        self._source, self._field, self._attr_icon = _AUTH_SENSORS[key]
        if key == "last_authentication":
            self._attr_device_class = SensorDeviceClass.ENUM
            self._attr_options = ["accepted", "rejected"]
        super().__init__(c, f"_door_{door}" if door else "")

    @property
    def native_value(self):
        event = self._current()
        if event is None:
            if self._key == "last_access_user" and self._restored_attributes.get("result") == "rejected":
                return _label(self.coordinator, "unknown_user")
            if (self._key != "last_input" or self._restored_attributes.get("card") in (None, "")):
                return self._restored_value
            event = self._restored_attributes
        if self._key == "last_access_user" and event.get("result") == "rejected":
            return _label(self.coordinator, "unknown_user")
        value = event.get(self._field) if event else None
        if (self._key == "last_input" and event.get("result") == "accepted" and value not in (None, "")
                and self.coordinator.config_entry.options.get(
                    CONF_SHOW_CARD_DESCRIPTION, DEFAULT_SHOW_CARD_DESCRIPTION)):
            card = str(value)
            descriptions = self.coordinator.hass.data[CARD_DESCRIPTIONS].descriptions
            description = descriptions.get(card)
            if description:
                return f"{description[:max(0, 252 - len(card))]} ({card})"[:255]
        return str(value)[:255] if value is not None and value != "" else None

    @property
    def extra_state_attributes(self):
        event = self._current()
        if event is None:
            event = self._restored_attributes
        attributes = dict(event)
        if self._key == "last_input" and event and event.get("result") == "accepted" and event.get("card") not in (None, ""):
            attributes["card_description"] = self.coordinator.hass.data[CARD_DESCRIPTIONS].descriptions.get(str(event["card"]))
        return attributes


class CardCountSensor(_Base):
    _key = "cards"
    _attr_translation_key = "cards"
    _attr_icon = "mdi:card-multiple-outline"

    @property
    def native_value(self):
        return self.coordinator.card_total


class UserCountSensor(_Base):
    _key = "users"
    _attr_translation_key = "users"
    _attr_icon = "mdi:account-group"

    @property
    def native_value(self):
        return len(self.coordinator.users)

    @property
    def extra_state_attributes(self):
        return {"users": {n: u.get("name") for n, u in self.coordinator.users.items()}}


class DoorStatusSensor(_Base):
    _key = "door"
    _attr_icon = "mdi:door"
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = list(DOOR_STATUS.values())
    _attr_translation_key = "door_status"

    def __init__(self, c: AccessCoordinator, idx: int):
        self._idx = idx
        self._door = idx + 1
        super().__init__(c, f"_{idx + 1}")

    @property
    def name(self):
        if self._door in self.coordinator._door_device_ids:
            return _label(self.coordinator, "status")
        name = _door_name(self.coordinator, self._idx + 1)
        if not name[1:2].isupper():
            name = name[:1].lower() + name[1:]
        return f"{_label(self.coordinator, 'status')} {name}"

    @property
    def native_value(self):
        st = self.coordinator.data.get("doorStatus", [])
        return DOOR_STATUS.get(st[self._idx], "invalid") if self._idx < len(st) else None

    @property
    def extra_state_attributes(self):
        d = self.coordinator.data
        pick = lambda k: d.get(k, [None] * (self._idx + 1))[self._idx] if self._idx < len(d.get(k, [])) else None
        return {"lock_status": pick("doorLockStatus"), "magnetic_status": pick("magneticStatus")}
