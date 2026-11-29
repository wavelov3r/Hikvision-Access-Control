"""Hikvision Access Control integration."""
from __future__ import annotations

import asyncio
import logging
import re
from datetime import datetime, timedelta
from typing import Any

import voluptuous as vol
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_HOST, CONF_PASSWORD, CONF_PORT, CONF_USERNAME, Platform
from homeassistant.core import HomeAssistant, ServiceCall, SupportsResponse
from homeassistant.exceptions import ConfigEntryAuthFailed, HomeAssistantError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import device_registry, entity_registry
from homeassistant.helpers.device_registry import ChildDeviceInfo, DeviceInfo
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .catalog import EventCatalog
from .api import AccessClient, ApiError, AuthError, StreamRejectedError
from .const import (
    AUTH_EVENT_NAME, CONF_EVENT_SOURCE, CONF_HTTPS, CONF_SDK_PORT, DEFAULT_SDK_PORT,
    DOMAIN, EVENT_NAME, SCAN_INTERVAL_SECONDS,
)
from .entity_ids import migrate_entity_ids
from .events import Event, event_door_name, event_door_number
from .sdk_stream import SdkStreamError, listen as sdk_listen

_LOGGER = logging.getLogger(__name__)
PLATFORMS = [Platform.SENSOR, Platform.BINARY_SENSOR, Platform.BUTTON]
USERS_REFRESH = timedelta(minutes=5)


class AccessCoordinator(DataUpdateCoordinator[dict]):
    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, client: AccessClient, info: dict):
        super().__init__(hass, _LOGGER, name=DOMAIN, config_entry=entry,
                         update_interval=timedelta(seconds=SCAN_INTERVAL_SECONDS))
        self.client = client
        self.info = info
        self.users: dict[str, dict] = {}
        self.card_users: dict[str, str] = {}
        self.door_names: dict[int, str] = {}
        self.door_numbers: set[int] = set()
        self._door_device_ids: dict[int, str] = {}
        self._parent_device_id: str | None = None
        self.card_total: int | None = None
        self._users_at: datetime | None = None
        self.last_event: dict[str, Any] | None = None
        self.last_authentication: dict[str, Any] | None = None
        self.last_accepted_authentication: dict[str, Any] | None = None
        self.last_rejected_authentication: dict[str, Any] | None = None
        self.last_door_event: dict[str, Any] | None = None
        # per-door state: {door: {"last_event"|"last_authentication"|...: data}}
        self.door_events: dict[int, dict[str, dict[str, Any]]] = {}
        self._seen_serial = -1
        self._stream_busy_notified = False
        self._stream_busy_id = f"{DOMAIN}_stream_busy_{entry.entry_id}"
        self._stream: asyncio.Task | None = None
        self._event_source_options = (
            entry.options.get(CONF_EVENT_SOURCE, "isapi"),
            entry.options.get(CONF_SDK_PORT, DEFAULT_SDK_PORT),
        )
        self.catalog = EventCatalog(Store(hass, 1, f"{DOMAIN}.{entry.entry_id}"))

    @property
    def device_info(self) -> DeviceInfo:
        i = self.info
        return DeviceInfo(
            identifiers={(DOMAIN, i.get("serialNumber") or self.client.host)},
            manufacturer="Hikvision", name=i.get("deviceName") or self.client.host,
            model=i.get("model"), sw_version=i.get("firmwareVersion"),
            configuration_url=self.client.base,
        )

    def door_name(self, door: int) -> str:
        prefix = "Door" if self.hass.config.language.startswith("en") else "Porta"
        return self.door_names.get(door) or f"{prefix} {door}"

    def setup_door_devices(self) -> None:
        """Register the parent before its logical door devices."""
        registry = device_registry.async_get(self.hass)
        parent = registry.async_get_or_create_from_info(
            config_entry_id=self.config_entry.entry_id, device_info=self.device_info,
        )
        self._parent_device_id = parent.id
        count = self.client.door_count or 0
        statuses = len(self.data.get("doorStatus", []))
        controls = set(self.client.control_doors)
        self.door_numbers = set(range(1, max(count, statuses) + 1)) | controls
        if len(self.door_numbers) <= 1:
            return
        serial = self.info.get("serialNumber") or self.client.host
        for door in sorted(self.door_numbers):
            child = registry.async_get_or_create_child_from_info(
                config_entry_id=self.config_entry.entry_id,
                device_info=ChildDeviceInfo(
                    identifiers={(DOMAIN, f"{serial}_door_{door}")},
                    name=self.door_name(door),
                    parent_device_id=parent.id,
                ),
            )
            self._door_device_ids[door] = child.id

    def door_device_info(self, door: int):
        if door not in self._door_device_ids:
            return self.device_info
        serial = self.info.get("serialNumber") or self.client.host
        return ChildDeviceInfo(
            identifiers={(DOMAIN, f"{serial}_door_{door}")},
            name=self.door_name(door),
            parent_device_id=self._parent_device_id,
        )

    def remove_single_door_duplicates(self) -> None:
        """Remove only the obsolete per-door event entities for a known single door."""
        if self.client.door_count != 1 or len(self.door_numbers) != 1:
            return
        door = next(iter(self.door_numbers))
        serial = self.info.get("serialNumber") or self.client.host
        keys = ("last_event", "last_event_time", "last_authentication", "last_access_user",
                "last_input", "last_access_card", "last_rejected_card")
        obsolete = {f"{serial}_{key}_door_{door}" for key in keys}
        registry = entity_registry.async_get(self.hass)
        for entity in entity_registry.async_entries_for_config_entry(registry, self.config_entry.entry_id):
            if entity.platform == DOMAIN and entity.unique_id in obsolete:
                registry.async_remove(entity.entity_id)

    def remove_old_input_sensors(self) -> None:
        """Retire the two previous credential sensors, including door-specific ones."""
        serial = self.info.get("serialNumber") or self.client.host
        registry = entity_registry.async_get(self.hass)
        old_ids = re.compile(
            rf"{re.escape(serial)}_(?:last_access_card|last_rejected_card)(?:_door_[1-9]\d*)?"
        )
        for entity in entity_registry.async_entries_for_config_entry(registry, self.config_entry.entry_id):
            if entity.platform == DOMAIN and old_ids.fullmatch(entity.unique_id):
                registry.async_remove(entity.entity_id)

    async def refresh_users(self) -> None:
        self.users = {u["employeeNo"]: u for u in await self.client.users()}
        self.card_total = await self.client.card_total()
        self.card_users = {}
        if self.card_total:
            try:
                cards = await self.client.cards()
            except ApiError as err:
                _LOGGER.warning("Cannot resolve card owners for %s: %s", self.client.host, err)
            else:
                owners: dict[str, set[str]] = {}
                for card in cards:
                    number, employee = card.get("cardNo"), card.get("employeeNo")
                    if number not in (None, "") and employee not in (None, ""):
                        owners.setdefault(str(number), set()).add(str(employee))
                self.card_users = {number: next(iter(employees)) for number, employees in owners.items()
                                   if len(employees) == 1}
        count = self.client.door_count
        if count is None:
            _LOGGER.warning("Cannot discover door names for %s: door count unavailable", self.client.host)
        else:
            for door in range(1, count + 1):
                try:
                    self.door_names[door] = await self.client.door_name(door)
                except ApiError as err:
                    _LOGGER.warning("Cannot read door %s name from %s: %s", door, self.client.host, err)
        if self._door_device_ids:
            registry = device_registry.async_get(self.hass)
            for door, device_id in self._door_device_ids.items():
                registry.async_update_child_device(device_id, name=self.door_name(door))
        self._users_at = datetime.now()

    async def _async_update_data(self) -> dict:
        try:
            status = await self.client.work_status() or {}
            if self._users_at is None or datetime.now() - self._users_at > USERS_REFRESH:
                await self.refresh_users()
        except AuthError as err:
            raise ConfigEntryAuthFailed from err
        except ApiError as err:
            raise UpdateFailed(str(err)) from err
        return status

    def start_stream(self) -> None:
        self._stream = self.config_entry.async_create_background_task(
            self.hass,
            self._listen_sdk() if self.config_entry.options.get(CONF_EVENT_SOURCE) == "sdk" else self._listen(),
            f"{DOMAIN}_stream_{self.client.host}")

    async def stop_stream(self) -> None:
        if self._stream:
            self._stream.cancel()
            try:
                await self._stream
            except asyncio.CancelledError:
                pass
        self._clear_stream_busy()

    async def _listen_sdk(self) -> None:
        delay = 2.0
        data = self.config_entry.data
        while True:
            try:
                async for ev in sdk_listen(
                    self.client.host, self.config_entry.options.get(CONF_SDK_PORT, DEFAULT_SDK_PORT),
                    data[CONF_USERNAME], data[CONF_PASSWORD],
                ):
                    delay = 2.0
                    self._handle(ev)
            except SdkStreamError as err:
                _LOGGER.error("SDK event stream %s stopped: %s", self.client.host, err)
                if not err.retry:
                    return
            except OSError as err:
                _LOGGER.error("Cannot start SDK event stream for %s: %s", self.client.host, err)
            await asyncio.sleep(delay)
            delay = min(delay * 2, 60.0)

    async def _listen(self) -> None:
        delay = 2.0
        while True:
            started = datetime.now().astimezone()
            try:
                async for ev in self.client.alert_stream():
                    delay = 2.0
                    self._clear_stream_busy()
                    if not self._is_stale(ev, started):
                        self._handle(ev)
            except asyncio.CancelledError:
                raise
            except AuthError:
                self.config_entry.async_start_reauth(self.hass)
                return  # no retry on rejected credentials
            except StreamRejectedError as err:
                _LOGGER.error("Event stream stopped for %s: %s; device users remain available",
                              self.client.host, err)
                return
            except Exception as err:  # noqa: BLE001 - keep the listener alive
                _LOGGER.warning("alertStream %s dropped: %s", self.client.host, err)
                if "deployExceedMax" in str(err):
                    self._notify_stream_busy()
            await asyncio.sleep(delay)
            delay = min(delay * 2, 60.0)

    def _notify_stream_busy(self) -> None:
        """Warn once per failure episode that the device has no free event-stream slot."""
        if self._stream_busy_notified:
            return
        from homeassistant.components import persistent_notification
        persistent_notification.async_create(
            self.hass,
            f"Il dispositivo {self.info.get('deviceName') or self.client.host} ({self.client.host}) "
            "rifiuta il flusso eventi ISAPI: ha raggiunto il numero massimo di connessioni "
            "(`deployExceedMax`). Gli eventi non vengono ricevuti finché un altro client "
            "(ad esempio un NVR, un'app o un'altra integrazione) non libera una connessione. "
            "L'integrazione continua a riprovare.",
            title="Hikvision Access Control: eventi non disponibili",
            notification_id=self._stream_busy_id,
        )
        self._stream_busy_notified = True

    def _clear_stream_busy(self) -> None:
        if self._stream_busy_notified:
            from homeassistant.components import persistent_notification
            persistent_notification.async_dismiss(self.hass, self._stream_busy_id)
            self._stream_busy_notified = False

    def _is_stale(self, ev: Event, started: datetime) -> bool:
        """The controller replays its stored log on connect: drop old events."""
        if ev.timestamp:
            try:
                ts = datetime.fromisoformat(ev.timestamp)
                if ts.tzinfo is None:
                    ts = ts.astimezone()
                if ts < started - timedelta(seconds=5):
                    return True
            except ValueError:
                pass
        serial = ev.detail.get("serialNo")
        if serial not in (None, ""):
            serial = int(serial)
            if serial <= self._seen_serial:
                return True
            self._seen_serial = serial
        return False

    def _handle(self, ev: Event) -> None:
        d = ev.detail
        emp = str(d.get("employeeNoString") or d.get("employeeNo") or "")
        user = self.users.get(emp) if emp else None
        card = d.get("cardNo")
        name = (user or {}).get("name") or d.get("name")
        if not name and card not in (None, ""):
            card_emp = self.card_users.get(str(card))
            if card_emp and (not emp or emp == card_emp):
                card_user = self.users.get(card_emp)
                if card_user and card_user.get("name"):
                    emp, name = card_emp, card_user["name"]
        entry = self.catalog.record(ev)
        count = self.client.door_count
        if count is not None and self.door_numbers:
            count = max(count, max(self.door_numbers))
        door_name = event_door_name(d, self.door_names, count)
        data = {
            "device": self.client.host, "code": ev.code, "type": ev.event_type,
            "name": entry["name"], "description": ev.description, "time": ev.timestamp,
            "display_name": f"{entry['name']} - {door_name}" if door_name else entry["name"],
            "door_name": door_name,
            "major": d.get("majorEventType"), "minor": d.get("subEventType"),
            "door": d.get("doorNo"), "card": card, "reader": d.get("cardReaderNo"),
            "employee_no": emp or None, "user": name,
            "verify_mode": d.get("currentVerifyMode"), "raw": d,
        }
        self.catalog.append_log({k: v for k, v in data.items() if k != "raw"} | {"forwarded": entry["forward"]})
        if not entry["forward"]:
            return
        self.last_event = data
        door = event_door_number(d, count)
        door_state = self.door_events.setdefault(door, {}) if door is not None else None
        if door_state is not None:
            door_state["last_event"] = data
            self.last_door_event = data
        self.hass.bus.async_fire(EVENT_NAME, data)
        result = ev.authentication_result
        if result:
            auth = {k: v for k, v in data.items() if k != "raw"} | {
                "result": result, "config_entry_id": self.config_entry.entry_id,
            }
            if auth["card"] is not None:
                auth["card"] = str(auth["card"])
            self.last_authentication = auth
            accepted = result == "accepted"
            if accepted:
                self.last_accepted_authentication = auth
            else:
                self.last_rejected_authentication = auth
            if door_state is not None:
                door_state["last_authentication"] = auth
                door_state["last_accepted_authentication" if accepted else "last_rejected_authentication"] = auth
            self.hass.bus.async_fire(AUTH_EVENT_NAME, auth)
        self.async_update_listeners()


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    from .panel import async_register_panel
    await async_register_panel(hass)
    d = entry.data
    client = AccessClient(d[CONF_HOST], d[CONF_PORT], d[CONF_USERNAME], d[CONF_PASSWORD], d.get(CONF_HTTPS, False))
    try:
        info = await client.device_info()
    except AuthError as err:
        await client.close()
        raise ConfigEntryAuthFailed from err
    except ApiError as err:
        await client.close()
        raise HomeAssistantError(str(err)) from err

    await client.load_capabilities()
    coordinator = AccessCoordinator(hass, entry, client, info)
    await coordinator.catalog.async_load()
    await coordinator.async_config_entry_first_refresh()
    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = coordinator
    entry.async_on_unload(entry.add_update_listener(_async_options_updated))
    coordinator.setup_door_devices()
    coordinator.remove_single_door_duplicates()
    coordinator.remove_old_input_sensors()
    migrate_entity_ids(hass, entry.entry_id, coordinator)
    coordinator.start_stream()
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    _register_services(hass)
    return True


async def _async_options_updated(hass: HomeAssistant, entry: ConfigEntry) -> None:
    coordinator: AccessCoordinator = hass.data[DOMAIN][entry.entry_id]
    current = (entry.options.get(CONF_EVENT_SOURCE, "isapi"),
               entry.options.get(CONF_SDK_PORT, DEFAULT_SDK_PORT))
    if current != coordinator._event_source_options:
        await hass.config_entries.async_reload(entry.entry_id)
    else:
        coordinator.async_update_listeners()


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if ok:
        coordinator: AccessCoordinator = hass.data[DOMAIN].pop(entry.entry_id)
        await coordinator.stop_stream()
        await coordinator.client.close()
        if not hass.data[DOMAIN]:
            for name in (*SERVICES, "get_event_log", "export_users", "import_users", "copy_users"):
                hass.services.async_remove(DOMAIN, name)
    return ok


def _coordinator(hass: HomeAssistant, call: ServiceCall) -> AccessCoordinator:
    coords: dict[str, AccessCoordinator] = hass.data.get(DOMAIN, {})
    entry_id = call.data.get("config_entry")
    if entry_id:
        if entry_id not in coords:
            raise HomeAssistantError("Unknown config_entry")
        return coords[entry_id]
    if len(coords) != 1:
        raise HomeAssistantError("Several controllers configured: specify config_entry")
    return next(iter(coords.values()))


_BASE = {vol.Optional("config_entry"): cv.string}
SERVICES: dict[str, vol.Schema] = {
    "set_user": vol.Schema({
        **_BASE,
        vol.Required("employee_no"): cv.string, vol.Required("name"): cv.string,
        vol.Required("doors"): vol.All(cv.ensure_list, [vol.Coerce(int)]),
        vol.Optional("pin"): vol.All(cv.string, vol.Length(min=1, max=8)),
        vol.Optional("valid_from"): cv.string, vol.Optional("valid_to"): cv.string,
        vol.Optional("enabled", default=True): cv.boolean,
        vol.Optional("room"): cv.string,
    }),
    "delete_user": vol.Schema({**_BASE, vol.Required("employee_no"): cv.string}),
    "add_card": vol.Schema({**_BASE, vol.Required("employee_no"): cv.string, vol.Required("card_no"): cv.string}),
    "delete_card": vol.Schema({**_BASE, vol.Required("card_no"): cv.string}),
    "open_door": vol.Schema({
        **_BASE, vol.Required("door"): vol.Coerce(int),
        vol.Optional("command", default="open"): vol.In(["open", "close", "alwaysOpen", "alwaysClose"]),
    }),
}


def _register_services(hass: HomeAssistant) -> None:
    if hass.services.has_service(DOMAIN, "set_user"):
        return

    async def handle(call: ServiceCall) -> None:
        c = _coordinator(hass, call)
        p = call.data
        try:
            if call.service == "set_user":
                await c.client.set_user(p["employee_no"], p["name"], p["doors"], p.get("pin"),
                                        p.get("valid_from"), p.get("valid_to"), p["enabled"], p.get("room"))
            elif call.service == "delete_user":
                await c.client.delete_user(p["employee_no"])
            elif call.service == "add_card":
                await c.client.add_card(p["employee_no"], p["card_no"])
            elif call.service == "delete_card":
                await c.client.delete_card(p["card_no"])
            elif call.service == "open_door":
                await c.client.door_command(p["door"], p["command"])
        except (ApiError, AuthError) as err:
            raise HomeAssistantError(str(err)) from err
        if call.service in ("set_user", "delete_user"):
            await c.refresh_users()
        await c.async_request_refresh()

    async def event_log(call: ServiceCall) -> dict:
        c = _coordinator(hass, call)
        items = list(c.catalog.log)[-call.data["limit"]:]
        return {"events": items}

    async def export_users(call: ServiceCall) -> dict:
        c = _coordinator(hass, call)
        try:
            return {"users": await c.client.export_users(call.data.get("employee_nos"))}
        except (ApiError, AuthError) as err:
            raise HomeAssistantError(str(err)) from err

    async def import_users(call: ServiceCall) -> dict:
        c = _coordinator(hass, call)
        try:
            res = await c.client.import_users(call.data["users"])
        except AuthError as err:
            raise HomeAssistantError(str(err)) from err
        await c.refresh_users()
        await c.async_request_refresh()
        return res

    async def copy_users(call: ServiceCall) -> dict:
        coords: dict[str, AccessCoordinator] = hass.data.get(DOMAIN, {})
        src, dst = coords.get(call.data["source"]), coords.get(call.data["target"])
        if not src or not dst or src is dst:
            raise HomeAssistantError("source and target must be two different configured devices")
        try:
            users = await src.client.export_users(call.data.get("employee_nos"))
            res = await dst.client.import_users(users)
        except (ApiError, AuthError) as err:
            raise HomeAssistantError(str(err)) from err
        await dst.refresh_users()
        await dst.async_request_refresh()
        return res

    users_item = vol.Schema({
        vol.Required("employee_no"): cv.string, vol.Required("name"): cv.string,
        vol.Optional("doors"): vol.All(cv.ensure_list, [vol.Coerce(int)]),
        vol.Optional("pin"): cv.string, vol.Optional("valid_from"): cv.string,
        vol.Optional("valid_to"): cv.string, vol.Optional("enabled"): cv.boolean,
        vol.Optional("room"): vol.Any(None, cv.string),
        vol.Optional("cards"): vol.All(cv.ensure_list, [cv.string]),
    })
    nos = {vol.Optional("employee_nos"): vol.All(cv.ensure_list, [cv.string])}
    for name, func, schema in (
        ("export_users", export_users, vol.Schema({**_BASE, **nos})),
        ("import_users", import_users, vol.Schema({**_BASE, vol.Required("users"): [users_item]})),
        ("copy_users", copy_users, vol.Schema({vol.Required("source"): cv.string,
                                                vol.Required("target"): cv.string, **nos})),
    ):
        hass.services.async_register(DOMAIN, name, func, schema=schema,
                                     supports_response=SupportsResponse.ONLY)
    for name, schema in SERVICES.items():
        hass.services.async_register(DOMAIN, name, handle, schema=schema)
    hass.services.async_register(
        DOMAIN, "get_event_log", event_log, supports_response=SupportsResponse.ONLY,
        schema=vol.Schema({**_BASE, vol.Optional("limit", default=50): vol.All(vol.Coerce(int), vol.Range(min=1, max=200))}))
