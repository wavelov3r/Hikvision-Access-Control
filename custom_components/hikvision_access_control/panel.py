"""Sidebar panel and websocket API for managing users and cards across devices."""
from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import voluptuous as vol
from homeassistant.components import panel_custom, websocket_api
from homeassistant.components.http import StaticPathConfig
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.storage import Store

from .api import ApiError, AuthError, user_doors
from .const import CARD_DESCRIPTIONS, DOMAIN
from .people import merge_people

PANEL_URL = "hikvision-access"
STATIC_URL = f"/{DOMAIN}_panel"
DEVICE_NOTES = f"{DOMAIN}_device_notes"


class CardDescriptions:
    """Persist descriptions by card code, independently of device assignments."""

    def __init__(self, store: Store, descriptions: dict[str, str]) -> None:
        self.store = store
        self.descriptions = descriptions
        self.lock = asyncio.Lock()

    @classmethod
    async def load(cls, store: Store) -> CardDescriptions:
        data = await store.async_load()
        if data is None:
            data = {}
        if not isinstance(data, dict) or any(
            not isinstance(k, str) or not k or not isinstance(v, str) for k, v in data.items()
        ):
            raise HomeAssistantError("Invalid card description storage")
        return cls(store, data)

    async def update(self, changes: list[dict[str, str]]) -> None:
        async with self.lock:
            codes = [item["card"] for item in changes]
            if len(set(codes)) != len(codes) or any(not code or code != code.strip() for code in codes):
                raise HomeAssistantError("Invalid card description codes")
            for item in changes:
                if self.descriptions.get(item["card"], "") != item["original"]:
                    raise HomeAssistantError("Card descriptions changed; refresh before saving")
            updated = self.descriptions.copy()
            for item in changes:
                description = item["description"].strip()
                if description:
                    updated[item["card"]] = description
                else:
                    updated.pop(item["card"], None)
            await self.store.async_save(updated)
            self.descriptions = updated


class DeviceNotes:
    """Persist notes per config entry, separately from the device."""

    def __init__(self, store: Store, notes: dict[str, str]) -> None:
        self.store = store
        self.notes = notes
        self.lock = asyncio.Lock()

    @classmethod
    async def load(cls, store: Store) -> DeviceNotes:
        data = await store.async_load()
        if data is None:
            data = {}
        if not isinstance(data, dict) or any(
            not isinstance(k, str) or not k or not isinstance(v, str) for k, v in data.items()
        ):
            raise HomeAssistantError("Invalid device notes storage")
        return cls(store, data)

    async def update(self, entry_id: str, original: str, note: str) -> None:
        async with self.lock:
            if self.notes.get(entry_id, "") != original:
                raise HomeAssistantError("Device notes changed; refresh before saving")
            updated = self.notes.copy()
            note = note.strip()
            if note:
                updated[entry_id] = note
            else:
                updated.pop(entry_id, None)
            await self.store.async_save(updated)
            self.notes = updated


def _coords(hass: HomeAssistant) -> dict[str, Any]:
    return hass.data.get(DOMAIN, {})


def _meta(entry_id: str, c: Any) -> dict[str, Any]:
    caps = c.client.caps.get("user") or {}
    return {
        "entry_id": entry_id, "name": c.info.get("deviceName") or c.client.host, "host": c.client.host,
        "model": c.info.get("model"), "doors": c.client.door_count or 0,
        "door_names": c.door_names,
        "max_doors": (caps.get("RightPlan") or {}).get("maxSize"),
        "pin": "password" in caps, "room": "roomNumber" in caps,
    }


async def _load(c: Any) -> list[dict]:
    try:
        return await c.client.export_users()
    except (ApiError, AuthError) as err:
        raise HomeAssistantError(f"{c.client.host}: {err}") from err


def _get(hass: HomeAssistant, entry_id: str) -> Any:
    c = _coords(hass).get(entry_id)
    if c is None:
        raise HomeAssistantError("unknown device")
    return c


async def _sync_cards(c: Any, emp: str, wanted: list[str]) -> None:
    have = {x["cardNo"] for x in await c.client.cards(emp)}
    for card in wanted:
        if card not in have:
            await c.client.add_card(emp, card)
    for card in have - set(wanted):
        await c.client.delete_card(card)


async def _sync_person(coords: dict[str, Any], msg: dict) -> dict:
    """Validate all device snapshots before applying any changes."""
    emp, name = msg["employee_no"].strip(), msg["name"].strip()
    cards = [card.strip() for card in msg["cards"]]
    if not emp or not name or any(not card for card in cards) or len(set(cards)) != len(cards):
        raise HomeAssistantError("Matricola, nome o schede non validi")
    targets = msg["targets"]
    if len({t["entry_id"] for t in targets}) != len(targets) or {t["entry_id"] for t in targets} != set(coords):
        raise HomeAssistantError("Elenco dispositivi cambiato; aggiorna la schermata")
    prepared = []
    for target in targets:
        entry_id = target["entry_id"]
        if entry_id not in coords:
            raise HomeAssistantError("Dispositivo non disponibile: aggiorna la schermata")
        c = coords[entry_id]
        doors = target["doors"]
        caps = c.client.caps.get("user") or {}
        plan = caps.get("RightPlan") or {}
        maximum = c.client.door_count
        limit = int(plan.get("maxSize", 0))
        if len(set(doors)) != len(doors) or any(d < 1 or maximum is None or d > maximum for d in doors):
            raise HomeAssistantError(f"{c.client.host}: porte non valide")
        if doors and (not limit or len(doors) > limit):
            raise HomeAssistantError(f"{c.client.host}: limite porte superato o non disponibile")
        current = await c.client.get_user(emp)
        all_cards = await c.client.cards()
        current_cards = sorted(str(card["cardNo"]) for card in all_cards if str(card.get("employeeNo")) == emp)
        expected = target["original"]
        if ((current is None) != (expected is None) or
                (current is not None and (
                    current.get("name", emp) != expected["name"] or
                    sorted(user_doors(current)) != sorted(expected["doors"]) or
                    current_cards != sorted(expected["cards"])))):
            raise HomeAssistantError(f"{c.client.host}: dati modificati; aggiorna prima di salvare")
        if target["remove"] and (doors or current is None):
            raise HomeAssistantError(f"{c.client.host}: rimozione non valida")
        if current and doors:
            needs_update = ((msg["sync_name"] and name != current.get("name", emp)) or
                            sorted(doors) != sorted(user_doors(current)))
            if needs_update and (not caps or any(k not in current for k in ("employeeNo", "userType", "Valid"))):
                raise HomeAssistantError(f"{c.client.host}: dati utente insufficienti per una modifica sicura")
            if sorted(doors) != sorted(user_doors(current)) and user_doors(current) and not current.get("RightPlan"):
                raise HomeAssistantError(f"{c.client.host}: programmi di accesso non disponibili")
        if doors and (msg["sync_name"] or current is None) and len(name) > int((caps.get("name") or {}).get("@max", 32)):
            raise HomeAssistantError(f"{c.client.host}: nome troppo lungo")
        if doors and (msg["sync_cards"] or current is None):
            if c.client.caps.get("card") is None:
                raise HomeAssistantError(f"{c.client.host}: gestione schede non disponibile")
            assigned = {str(card["cardNo"]) for card in all_cards if str(card.get("employeeNo")) != emp}
            if assigned.intersection(cards):
                raise HomeAssistantError(f"{c.client.host}: una scheda appartiene già a un altro utente")
            card_max = int(((c.client.caps.get("card") or {}).get("cardNo") or {}).get("@max", 20))
            if any(len(card) > card_max for card in cards):
                raise HomeAssistantError(f"{c.client.host}: codice scheda troppo lungo")
        prepared.append((entry_id, c, target, current, current_cards))

    if not any(t["doors"] or (current and not t["remove"]) for _, _, t, current, _ in prepared):
        if any(t["remove"] and current for _, _, t, current, _ in prepared) and not msg.get("confirm_delete_all"):
            raise HomeAssistantError("Conferma la rimozione dall'ultimo dispositivo")
    source = next((current for _, _, _, current, _ in prepared if current), {})
    results = {}
    for entry_id, c, target, current, current_cards in prepared:
        doors = target["doors"]
        changed = False
        try:
            if not doors and current is not None and target["remove"]:
                for card in current_cards:
                    await c.client.delete_card(card)
                await c.client.delete_user(emp)
                changed = True
            elif doors:
                chosen_name = name if msg["sync_name"] or current is None else current.get("name", emp)
                if current is None:
                    valid = source.get("Valid") or {}
                    room = source.get("roomNumber") if "roomNumber" in (c.client.caps.get("user") or {}) else None
                    await c.client.set_user(emp, chosen_name, doors, begin=valid.get("beginTime"),
                                            end=valid.get("endTime"), enabled=valid.get("enable", True),
                                            room=str(room) if room else None)
                    changed = True
                elif chosen_name != current.get("name", emp) or sorted(doors) != sorted(user_doors(current)):
                    await c.client.update_panel_user(current, chosen_name, doors)
                    changed = True
                if (msg["sync_cards"] or current is None) and sorted(cards) != current_cards:
                    await _sync_cards(c, emp, cards)
                    changed = True
            if changed:
                actual = await c.client.get_user(emp)
                actual_cards = sorted(str(card["cardNo"]) for card in await c.client.cards(emp))
                if target["remove"]:
                    if actual is not None or actual_cards:
                        raise ApiError("rimozione inviata ma non ancora confermata dal dispositivo")
                else:
                    expected_cards = sorted(cards) if msg["sync_cards"] or current is None else current_cards
                    if (actual is None or actual.get("name", emp) != chosen_name or
                            sorted(user_doors(actual)) != sorted(doors) or actual_cards != expected_cards):
                        raise ApiError("modifiche inviate ma non confermate dal dispositivo")
                await c.refresh_users()
            results[entry_id] = {"ok": True}
        except (ApiError, AuthError, HomeAssistantError) as err:
            results[entry_id] = {"ok": False, "error": str(err)}
            break
    return results


@callback
def async_register_ws(hass: HomeAssistant) -> None:
    ws = websocket_api.websocket_command
    asyn = websocket_api.async_response

    @ws({vol.Required("type"): f"{DOMAIN}/people"})
    @websocket_api.require_admin
    @asyn
    async def people(hass: HomeAssistant, connection, msg) -> None:
        coords = _coords(hass)
        try:
            lists = await asyncio.gather(*(_load(c) for c in coords.values()))
        except Exception as err:  # noqa: BLE001
            connection.send_error(msg["id"], "failed", str(err))
            return
        per = dict(zip(coords, lists))
        connection.send_result(msg["id"], {
            "devices": [_meta(k, c) for k, c in coords.items()],
            "people": merge_people(per),
            "card_descriptions": dict(hass.data[CARD_DESCRIPTIONS].descriptions),
            "device_notes": dict(hass.data[DEVICE_NOTES].notes),
        })

    @ws({
        vol.Required("type"): f"{DOMAIN}/set_device_note",
        vol.Required("entry_id"): str,
        vol.Required("original"): str,
        vol.Required("note"): str,
    })
    @websocket_api.require_admin
    @asyn
    async def set_device_note(hass: HomeAssistant, connection, msg) -> None:
        try:
            _get(hass, msg["entry_id"])
            await hass.data[DEVICE_NOTES].update(msg["entry_id"], msg["original"], msg["note"])
        except (HomeAssistantError, OSError) as err:
            connection.send_error(msg["id"], "failed", str(err))
            return
        connection.send_result(msg["id"], {"ok": True})

    @ws({
        vol.Required("type"): f"{DOMAIN}/set_card_descriptions",
        vol.Required("changes"): [vol.Schema({
            vol.Required("card"): str, vol.Required("description"): str, vol.Required("original"): str,
        })],
    })
    @websocket_api.require_admin
    @asyn
    async def set_card_descriptions(hass: HomeAssistant, connection, msg) -> None:
        try:
            await hass.data[CARD_DESCRIPTIONS].update(msg["changes"])
        except (HomeAssistantError, OSError) as err:
            connection.send_error(msg["id"], "failed", str(err))
            return
        for coordinator in _coords(hass).values():
            coordinator.async_update_listeners()
        connection.send_result(msg["id"], {"ok": True})

    @ws({
        vol.Required("type"): f"{DOMAIN}/save_user", vol.Required("entry_id"): str,
        vol.Required("user"): vol.Schema({
            vol.Required("employee_no"): str, vol.Required("name"): str,
            vol.Optional("doors"): [vol.Coerce(int)], vol.Optional("pin"): vol.Any(None, str),
            vol.Optional("room"): vol.Any(None, str), vol.Optional("enabled"): bool,
            vol.Optional("valid_from"): vol.Any(None, str), vol.Optional("valid_to"): vol.Any(None, str),
            vol.Optional("cards"): [str],
        }),
    })
    @websocket_api.require_admin
    @asyn
    async def save_user(hass: HomeAssistant, connection, msg) -> None:
        c, u = _get(hass, msg["entry_id"]), msg["user"]
        try:
            if not u.get("doors"):
                raise HomeAssistantError("Seleziona almeno una porta")
            await c.client.set_user(u["employee_no"], u["name"], u["doors"], u.get("pin") or None,
                                    u.get("valid_from"), u.get("valid_to"), u.get("enabled", True),
                                    u.get("room") or None)
            if "cards" in u:
                await _sync_cards(c, u["employee_no"], u["cards"])
            await c.refresh_users()
        except (ApiError, AuthError, HomeAssistantError) as err:
            connection.send_error(msg["id"], "failed", str(err))
            return
        connection.send_result(msg["id"], {"ok": True})

    @ws({vol.Required("type"): f"{DOMAIN}/delete_user", vol.Required("entry_id"): str,
         vol.Required("employee_no"): str})
    @websocket_api.require_admin
    @asyn
    async def delete_user(hass: HomeAssistant, connection, msg) -> None:
        c = _get(hass, msg["entry_id"])
        try:
            for card in await c.client.cards(msg["employee_no"]):
                await c.client.delete_card(card["cardNo"])
            await c.client.delete_user(msg["employee_no"])
            await c.refresh_users()
        except (ApiError, AuthError) as err:
            connection.send_error(msg["id"], "failed", str(err))
            return
        connection.send_result(msg["id"], {"ok": True})

    @ws({
        vol.Required("type"): f"{DOMAIN}/copy", vol.Required("source"): str,
        vol.Required("employee_no"): str,
        vol.Required("targets"): [vol.Schema({
            vol.Required("entry_id"): str, vol.Required("doors"): [vol.Coerce(int)],
            vol.Optional("employee_no"): str, vol.Optional("pin"): vol.Any(None, str),
            vol.Optional("room"): vol.Any(None, str),
        })],
    })
    @websocket_api.require_admin
    @asyn
    async def copy(hass: HomeAssistant, connection, msg) -> None:
        src = _get(hass, msg["source"])
        try:
            exported = await src.client.export_users([msg["employee_no"]])
        except (ApiError, AuthError) as err:
            connection.send_error(msg["id"], "failed", str(err))
            return
        if not exported:
            connection.send_error(msg["id"], "not_found", "user not found on the source device")
            return
        base, results = exported[0], {}
        for t in msg["targets"]:
            dst = _get(hass, t["entry_id"])
            user = base | {"doors": t["doors"], "employee_no": t.get("employee_no") or base["employee_no"],
                           "pin": t.get("pin") or None, "room": t.get("room") or base.get("room")}
            if not dst.client.supports_users:
                results[t["entry_id"]] = {"imported": 0, "errors": ["users not supported"]}
                continue
            if "roomNumber" not in (dst.client.caps.get("user") or {"roomNumber": 1}):
                user["room"] = None
            results[t["entry_id"]] = await dst.client.import_users([user])
            await dst.refresh_users()
        connection.send_result(msg["id"], results)

    @ws({
        vol.Required("type"): f"{DOMAIN}/sync_person",
        vol.Required("employee_no"): str, vol.Required("name"): str,
        vol.Required("cards"): [str], vol.Required("sync_name"): bool,
        vol.Required("sync_cards"): bool, vol.Required("confirm_delete_all"): bool,
        vol.Required("targets"): [vol.Schema({
            vol.Required("entry_id"): str, vol.Required("doors"): [vol.Coerce(int)],
            vol.Required("remove"): bool,
            vol.Required("original"): vol.Any(None, vol.Schema({
                vol.Required("name"): str, vol.Required("doors"): [vol.Coerce(int)],
                vol.Required("cards"): [str],
            })),
        })],
    })
    @websocket_api.require_admin
    @asyn
    async def sync_person(hass: HomeAssistant, connection, msg) -> None:
        try:
            result = await _sync_person(_coords(hass), msg)
        except (ApiError, AuthError, HomeAssistantError) as err:
            connection.send_error(msg["id"], "failed", str(err))
            return
        connection.send_result(msg["id"], result)

    for handler in (people, set_device_note, set_card_descriptions, save_user, delete_user, copy, sync_person):
        websocket_api.async_register_command(hass, handler)


async def async_register_panel(hass: HomeAssistant) -> None:
    lock = hass.data.setdefault(f"{DOMAIN}_panel_lock", asyncio.Lock())
    async with lock:
        if hass.data.get(f"{DOMAIN}_panel"):
            return
        if CARD_DESCRIPTIONS not in hass.data:
            hass.data[CARD_DESCRIPTIONS] = await CardDescriptions.load(Store(hass, 1, CARD_DESCRIPTIONS))
        if DEVICE_NOTES not in hass.data:
            hass.data[DEVICE_NOTES] = await DeviceNotes.load(Store(hass, 1, DEVICE_NOTES))
        if not hass.data.get(f"{DOMAIN}_panel_ws"):
            async_register_ws(hass)
            hass.data[f"{DOMAIN}_panel_ws"] = True
        if not hass.data.get(f"{DOMAIN}_panel_static"):
            www = Path(__file__).parent / "frontend"
            await hass.http.async_register_static_paths([StaticPathConfig(STATIC_URL, str(www), False)])
            hass.data[f"{DOMAIN}_panel_static"] = True
        await panel_custom.async_register_panel(
            hass, webcomponent_name="hikvision-access-panel", frontend_url_path=PANEL_URL,
            module_url=f"{STATIC_URL}/panel.js?v=15",
            sidebar_title="Hikvision Access" if hass.config.language.startswith("en") else "Accessi Hikvision",
            sidebar_icon="mdi:door-closed-lock", require_admin=True, config={},
        )
        hass.data[f"{DOMAIN}_panel"] = True
