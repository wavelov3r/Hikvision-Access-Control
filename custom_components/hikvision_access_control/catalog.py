"""Event catalog (names, forward flags) and rolling event log."""
from __future__ import annotations

from collections import deque
from typing import Any

from .acs_codes import ACS_EVENTS
from .events import Event

LOG_SIZE = 200
SAVE_DELAY = 10


_INTERCOM_ALARMS = {
    1: "Allarme zona citofono", 2: "Manomissione citofono", 3: "Allarme coercizione citofono",
    4: "Troppi codici errati citofono", 5: "Porta non aperta", 6: "Porta non chiusa",
    7: "Allarme SOS citofono", 8: "Allarme citofono", 14: "Allarme lista nera citofono",
    17: "Suonata citofono", 18: "Chiamata citofono annullata", 23: "Porta forzata",
}
_FORWARDED_INTERCOM_ALARMS = frozenset({1, 2, 3, 4, 5, 6, 7, 17, 23})


_GENERAL_ALARMS = {
    0: "Ingresso allarme", 2: "Perdita video", 3: "Rilevamento movimento citofono",
    6: "Manomissione video", 8: "Accesso illegale",
}


def default_name(ev: Event) -> str:
    if ev.event_type == "GeneralAlarm":
        kind = ev.detail.get("sdkAlarmType")
        return _GENERAL_ALARMS.get(kind, f"Allarme generale {kind}")
    if ev.event_type == "VideoIntercomAlarm":
        kind = ev.detail.get("sdkAlarmType")
        return _INTERCOM_ALARMS.get(kind, f"Allarme citofono {kind}")
    if ev.event_type == "VideoIntercomEvent":
        return {
            1: "Sblocco citofono", 3: "Autenticazione citofono",
            5: "Scheda citofono non valida", 6: "Emissione scheda citofono",
            8: "Stato contatto porta citofono",
        }.get(ev.detail.get("sdkEventType"), f"Evento citofono {ev.detail.get('sdkEventType')}")
    if ev.event_type == "AccessControllerEvent":
        try:
            key = (int(ev.detail.get("majorEventType")), int(ev.detail.get("subEventType")))
        except (TypeError, ValueError):
            key = None
        if key in ACS_EVENTS:
            return ACS_EVENTS[key][1]
        if key:
            return f"Evento accessi {key[0]:#x}/{key[1]:#x}"
    return ev.description or ev.event_type


class EventCatalog:
    """`store` must provide async_load() and async_delay_save(data_func, delay)."""

    def __init__(self, store: Any):
        self._store = store
        self.entries: dict[str, dict[str, Any]] = {}
        self.log: deque[dict[str, Any]] = deque(maxlen=LOG_SIZE)

    async def async_load(self) -> None:
        data = await self._store.async_load() or {}
        self.entries = data.get("entries", {})
        self.log.extend(data.get("log", []))

    def _save(self) -> None:
        self._store.async_delay_save(
            lambda: {"entries": self.entries, "log": list(self.log)}, SAVE_DELAY)

    def record(self, ev: Event) -> dict[str, Any]:
        """Register the event; returns its catalog entry {name, forward, seen}."""
        entry = self.entries.get(ev.code)
        if entry is None:
            entry = {
                "name": default_name(ev),
                "default_name": default_name(ev),
                # housekeeping events of non-access types are noisy: opt-in
                "forward": ev.event_type == "AccessControllerEvent" or (
                    ev.event_type == "VideoIntercomEvent" and ev.detail.get("sdkEventType") in (1, 3, 5)
                ) or (
                    ev.event_type == "VideoIntercomAlarm"
                    and ev.detail.get("sdkAlarmType") in _FORWARDED_INTERCOM_ALARMS
                ),
                "seen": 0,
            }
            self.entries[ev.code] = entry
        entry["seen"] += 1
        self._save()
        return entry

    def append_log(self, item: dict[str, Any]) -> None:
        self.log.append(item)
        self._save()

    def update(self, code: str, name: str | None = None, forward: bool | None = None) -> None:
        entry = self.entries[code]
        if name is not None:
            entry["name"] = name.strip() or entry["default_name"]
        if forward is not None:
            entry["forward"] = forward
        self._save()

    def set_forwarded(self, codes: set[str]) -> None:
        for code, entry in self.entries.items():
            entry["forward"] = code in codes
        self._save()

    def label(self, code: str) -> str:
        e = self.entries[code]
        return f"{e['name']} ({code}) x{e['seen']}"
