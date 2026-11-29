"""Parsing of ISAPI alertStream messages (multipart, XML or JSON)."""
from __future__ import annotations

import json
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from typing import Any, Iterator

_AUTH_ACCEPTED = frozenset({1, 2, 40, 43, 46, 69, 72, 75, 77, 101, 153, 179, 181})
_AUTH_REJECTED = frozenset({
    3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 39, 41, 42, 44, 45, 47, 48, 49,
    70, 71, 73, 74, 76, 78, 79, 80, 102, 103, 117, 118, 119, 151, 152,
    154, 155, 162, 163, 164, 180,
})


@dataclass
class Event:
    device: str
    event_type: str
    state: str = ""
    description: str = ""
    channel: int | None = None
    timestamp: str = ""
    detail: dict[str, Any] = field(default_factory=dict)

    @property
    def code(self) -> str:
        """Stable identifier used for the event catalog."""
        if self.event_type == "AccessControllerEvent":
            return f"acs:{self.detail.get('majorEventType')}:{self.detail.get('subEventType')}"
        if self.event_type == "VideoIntercomEvent":
            return f"intercom:{self.detail.get('sdkEventType')}"
        if self.event_type == "GeneralAlarm":
            return f"alarm_v30:{self.detail.get('sdkAlarmType')}"
        if self.event_type == "VideoIntercomAlarm":
            return f"intercom_alarm:{self.detail.get('sdkAlarmType')}"
        return self.event_type

    @property
    def is_replay(self) -> bool:
        # The ACS replays its stored log on connect; live events have currentEvent true
        # only in the live part, so callers must also track serialNo.
        return False

    @property
    def authentication_result(self) -> str | None:
        if self.event_type == "VideoIntercomAlarm":
            # repeated wrong door codes
            return "rejected" if self.detail.get("sdkAlarmType") == 4 else None
        if self.event_type == "VideoIntercomEvent":
            kind = self.detail.get("sdkEventType")
            if kind == 5:
                return "rejected"
            # 1 code, 3 card, 8 face, 9 fingerprint; other types are remote or app unlocks
            if kind == 1 and self.detail.get("unlockType") in (1, 3, 8, 9):
                return "accepted"
            if kind == 3:
                return {1: "accepted", 2: "rejected"}.get(self.detail.get("authResult"))
            return None
        if self.event_type != "AccessControllerEvent":
            return None
        major = self.detail.get("majorEventType")
        minor = self.detail.get("subEventType")
        if not all(
            type(value) is int or (isinstance(value, str) and value.isascii() and value.isdigit())
            for value in (major, minor)
        ):
            return None
        major, minor = int(major), int(minor)
        if major != 5:
            return None
        if minor in _AUTH_ACCEPTED:
            return "accepted"
        if minor in _AUTH_REJECTED:
            return "rejected"
        return None

    def to_dict(self) -> dict[str, Any]:
        return {
            "device": self.device, "code": self.code, "type": self.event_type,
            "state": self.state, "description": self.description,
            "channel": self.channel, "timestamp": self.timestamp, "detail": self.detail,
        }


def _strip_ns(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def event_door_number(detail: dict[str, Any], count: int | None) -> int | None:
    value = detail.get("doorNo")
    if isinstance(value, bool) or not re.fullmatch(r"[0-9]+", str(value or "")):
        return None
    door = int(value)
    if door < 1 or (count is not None and door > count):
        return None
    return door


def event_door_name(detail: dict[str, Any], names: dict[int, str], count: int | None) -> str | None:
    door = event_door_number(detail, count)
    if door is None:
        return None
    return names.get(door) or f"Porta {door}"


def _xml_to_dict(el: ET.Element) -> Any:
    children = list(el)
    if not children:
        return (el.text or "").strip()
    return {_strip_ns(c.tag): _xml_to_dict(c) for c in children}


def parse_body(body: str, content_type: str, device: str) -> Event | None:
    body = body.strip()
    if not body:
        return None
    if "json" in content_type.lower() or body.startswith("{"):
        data = json.loads(body)
    else:
        root = ET.fromstring(body)
        data = _xml_to_dict(root)
    if not isinstance(data, dict) or "eventType" not in data:
        return None
    etype = data["eventType"]
    count = data.get("activePostCount")
    if (
        isinstance(etype, str) and etype.lower() == "videoloss"
        and str(data.get("eventState", "")).lower() == "inactive"
        and (type(count) is int and count in (0, 1) or count in ("0", "1"))
    ):
        return None
    detail = data.get(etype) if isinstance(data.get(etype), dict) else {}
    channel = data.get("channelID")
    try:
        channel = int(channel) if channel not in (None, "") else None
    except (TypeError, ValueError):
        channel = None
    return Event(
        device=device, event_type=etype, state=str(data.get("eventState", "")),
        description=str(data.get("eventDescription", "")), channel=channel,
        timestamp=str(data.get("dateTime", "")), detail=detail,
    )


_PART = re.compile(r"Content-Type:\s*([^\r\n]+)\r?\n(?:Content-Length:[^\r\n]*\r?\n)?\r?\n", re.I)


def split_parts(text: str) -> Iterator[tuple[str, str]]:
    """Yield (content_type, body) from a buffered multipart text."""
    for chunk in re.split(r"--boundary[^\r\n]*", text):
        m = _PART.search(chunk)
        if m:
            yield m.group(1), chunk[m.end():]
