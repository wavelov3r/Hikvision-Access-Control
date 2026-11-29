"""Entity ID suggestions and migration."""
from __future__ import annotations

import re

from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry, entity_registry
from homeassistant.util import slugify

from .const import DOMAIN

PREFIX = "hikaccess_"


def suggested_entity_id(domain: str, device_name: str, key: str) -> str:
    return f"{domain}.{PREFIX}{slugify(f'{device_name}_{key}')}"


def door_entity_id(domain: str, device_name: str, door_name: str, key: str) -> str:
    return suggested_entity_id(domain, device_name, f"{door_name}_{key}")


_DOOR_EVENTS = (
    "last_event", "last_authentication", "last_access_user",
    "last_access_card", "last_rejected_card",
)


def _door_identity(domain: str, unique_id: str):
    if domain == "sensor":
        match = re.fullmatch(
            rf"(.+)_({'|'.join(_DOOR_EVENTS)})_door_([1-9]\d*)", unique_id
        )
        if match:
            return match.group(1), int(match.group(3)), match.group(2), f"{match.group(2)}_door_{match.group(3)}"
        match = re.fullmatch(r"(.+)_door_([1-9]\d*)", unique_id)
        if match:
            return match.group(1), int(match.group(2)), "door", f"door_{match.group(2)}"
    elif domain == "button":
        match = re.fullmatch(r"(.+)_open_door_([1-9]\d*)", unique_id)
        if match:
            return match.group(1), int(match.group(2)), "apri", f"apri_porta_{match.group(2)}"
    return None


def _matches_old_id(object_id: str, device_names: set[str], old_key: str) -> bool:
    for name in device_names:
        old = slugify(f"{name}_{old_key}")
        for prefix in ("", PREFIX):
            # HA's collision allocator starts at 2; such IDs cannot be
            # distinguished from a deliberate customization with that suffix.
            if re.fullmatch(rf"{re.escape(prefix + old)}(?:_(?:[2-9]|[1-9]\d+))?", object_id):
                return True
    return False


def migrate_entity_ids(hass: HomeAssistant, entry_id: str, coordinator=None) -> None:
    registry = entity_registry.async_get(hass)
    devices = device_registry.async_get(hass)
    if coordinator is None:
        coordinator = getattr(hass, "data", {}).get(DOMAIN, {}).get(entry_id)
    for entity in entity_registry.async_entries_for_config_entry(registry, entry_id):
        if entity.platform != DOMAIN:
            continue
        domain, object_id = entity.entity_id.split(".", 1)
        identity = _door_identity(domain, entity.unique_id)
        if identity:
            serial, door, key, old_key = identity
            device = devices.async_get(entity.device_id) if entity.device_id else None
            name = None
            if coordinator is not None:
                name = coordinator.info.get("deviceName") or coordinator.client.host
            name = name or (device.name if device else None) or serial
            old_names = {name}
            if device:
                old_names.update(n for n in (device.name, device.name_by_user) if n)
            if not _matches_old_id(object_id, old_names, old_key):
                continue
            language = getattr(getattr(hass, "config", None), "language", "") or ""
            fallback = "Door" if language.startswith("en") else "Porta"
            door_name = (coordinator.door_names.get(door) if coordinator is not None else None) or f"{fallback} {door}"
            target = door_entity_id(domain, name, door_name, key)
            new_id = registry.async_get_available_entity_id(domain, target.split(".", 1)[1])
            registry.async_update_entity(entity.entity_id, new_entity_id=new_id)
            continue
        if object_id.startswith(PREFIX):
            continue
        object_id = PREFIX + object_id
        new_id = registry.async_get_available_entity_id(domain, object_id)
        registry.async_update_entity(entity.entity_id, new_entity_id=new_id)
