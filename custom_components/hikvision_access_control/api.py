"""Async ISAPI client for Hikvision access controllers (HTTP Digest)."""
from __future__ import annotations

import asyncio
import json
import logging
import re
from typing import Any, AsyncIterator
from xml.etree import ElementTree as ET

import httpx

from .events import Event, parse_body

_LOGGER = logging.getLogger(__name__)

JSON = "?format=json"


async def _error_status(response: httpx.Response) -> str:
    """Extract only ISAPI status codes from a bounded error response."""
    data = bytearray()
    try:
        async with asyncio.timeout(2):
            async for chunk in response.aiter_bytes():
                if len(data) + len(chunk) > 8192:
                    return "body too large"
                data.extend(chunk)
    except (TimeoutError, httpx.HTTPError):
        return "body unavailable"
    if not data:
        return "empty body"
    try:
        if "json" in response.headers.get("content-type", "").lower():
            parsed = json.loads(data)
            if not isinstance(parsed, dict):
                return "unrecognized body"
            values = [str(parsed.get(key, "")) for key in ("statusCode", "subStatusCode")]
        else:
            root = ET.fromstring(data)
            if root.tag.rsplit("}", 1)[-1] != "ResponseStatus":
                return "unrecognized body"
            fields = {child.tag.rsplit("}", 1)[-1]: child.text for child in root}
            values = [str(fields.get(key) or "") for key in ("statusCode", "subStatusCode")]
    except (ValueError, ET.ParseError):
        return "unrecognized body"
    status, substatus = values
    status = status if re.fullmatch(r"[0-9]{1,6}", status) else "unavailable"
    substatus = substatus if re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,63}", substatus) else "unavailable"
    return f"statusCode={status}; subStatusCode={substatus}"


def _auth_diagnostics(response: httpx.Response) -> str:
    challenges = response.headers.get_list("www-authenticate")
    schemes = sorted({
        match.group(1).lower() for header in challenges
        if (match := re.match(r"\s*(digest|basic)\b", header, re.I))
    })
    stale = any(re.search(r'\bstale\s*=\s*"?true"?', header, re.I) for header in challenges)
    return (f"prior statuses={[item.status_code for item in response.history]}; "
            f"authorization sent={'authorization' in response.request.headers}; "
            f"challenges={schemes}; stale={stale}")


class AuthError(Exception):
    """Credentials rejected (never retry automatically: avoids device lockout)."""


class ApiError(Exception):
    """Generic communication or protocol error."""


class StreamRejectedError(ApiError):
    """The authenticated event-stream operation was rejected."""


def user_doors(user: dict) -> list[int]:
    try:
        plans = user.get("RightPlan") or []
        if plans:
            return [int(plan["doorNo"]) for plan in plans]
        return [int(door.strip()) for door in str(user.get("doorRight") or "").split(",") if door.strip()]
    except (KeyError, TypeError, ValueError) as err:
        raise ApiError("invalid user door permissions") from err


class AccessClient:
    def __init__(self, host: str, port: int, user: str, password: str, https: bool = False):
        self.host = host
        self.base = f"{'https' if https else 'http'}://{host}:{port}"
        self.caps: dict[str, dict | None] = {}
        self.control_doors: range = range(0)
        self._new_auth = lambda: httpx.DigestAuth(user, password)
        self._request_lock = asyncio.Lock()
        self._http = httpx.AsyncClient(
            verify=False,
            timeout=httpx.Timeout(10.0, read=None),
        )

    async def close(self) -> None:
        await self._http.aclose()

    async def _request(self, method: str, path: str, **kw: Any) -> httpx.Response:
        async with self._request_lock:
            try:
                r = await self._http.request(
                    method, self.base + path, timeout=10, auth=self._new_auth(), **kw
                )
            except httpx.HTTPError as err:
                raise ApiError(f"{method} {path}: {err}") from err
            if r.status_code == 401:
                status = await _error_status(r)
                _LOGGER.warning("HTTP 401 from %s for %s %s (%s; %s)",
                                self.host, method, path, _auth_diagnostics(r), status)
                if ("authorization" in r.request.headers and not r.headers.get_list("www-authenticate")
                        and status == "statusCode=4; subStatusCode=invalidOperation"):
                    raise ApiError(f"{method} {path} -> 401 ({status})")
                raise AuthError(f"{self.host}: {method} {path}")
            return r

    async def _json(self, method: str, path: str, body: dict | None = None) -> dict:
        r = await self._request(method, path, json=body) if body is not None else await self._request(method, path)
        if r.status_code != 200:
            raise ApiError(f"{method} {path} -> {r.status_code}: {r.text[:200]}")
        data = r.json()
        status = data.get("statusCode")
        if status not in (None, 1):
            raise ApiError(f"{path}: {data.get('statusString')} ({data.get('subStatusCode')})")
        return data

    async def device_info(self) -> dict[str, str]:
        r = await self._request("GET", "/ISAPI/System/deviceInfo")
        if r.status_code != 200:
            raise ApiError(f"deviceInfo -> {r.status_code}")
        root = ET.fromstring(r.text)
        return {c.tag.rsplit("}", 1)[-1]: (c.text or "") for c in root}

    async def load_capabilities(self) -> None:
        """Read user/card capabilities (limits differ per model: ACS vs door station)."""
        for key, name in (("user", "UserInfo"), ("card", "CardInfo")):
            try:
                data = await self._json("GET", f"/ISAPI/AccessControl/{name}/capabilities" + JSON)
                self.caps[key] = data.get(name) or {}
            except ApiError:
                self.caps[key] = None

        try:
            await self.load_door_control_capabilities()
        except ApiError as err:
            _LOGGER.warning("Cannot discover door controls on %s: %s", self.host, err)

    async def load_door_control_capabilities(self) -> None:
        path = "/ISAPI/AccessControl/RemoteControl/door/capabilities"
        response = await self._request("GET", path)
        if response.status_code != 200:
            raise ApiError(f"{path} -> {response.status_code}")
        try:
            root = ET.fromstring(response.text)
        except ET.ParseError as err:
            raise ApiError(f"{path}: invalid XML") from err
        if root.tag.rsplit("}", 1)[-1] != "RemoteControlDoor":
            raise ApiError(f"{path}: unexpected XML response")
        fields = {child.tag.rsplit("}", 1)[-1]: child for child in root}
        command = fields.get("cmd")
        door = fields.get("doorNo")
        if command is None or door is None:
            raise ApiError(f"{path}: missing cmd or doorNo")
        options = {item.strip() for item in command.get("opt", "").split(",")}
        if "open" not in options:
            self.control_doors = range(0)
            return
        try:
            minimum = int(door.attrib["min"])
            maximum = int(door.attrib["max"])
        except (KeyError, ValueError) as err:
            raise ApiError(f"{path}: invalid door range") from err
        if minimum < 1 or maximum < minimum or maximum >= 65535:
            raise ApiError(f"{path}: invalid door range")
        self.control_doors = range(minimum, maximum + 1)

    @property
    def supports_users(self) -> bool:
        return self.caps.get("user") is not None

    @property
    def door_count(self) -> int | None:
        maximum = ((self.caps.get("user") or {}).get("RightPlan", {})
                   .get("doorNo", {}).get("@max"))
        try:
            count = int(maximum)
        except (TypeError, ValueError):
            return None
        return count if count > 0 else None

    async def door_name(self, door: int) -> str:
        path = f"/ISAPI/AccessControl/Door/param/{door}"
        r = await self._request("GET", path)
        if r.status_code != 200:
            raise ApiError(f"{path} -> {r.status_code}")
        try:
            root = ET.fromstring(r.text)
        except ET.ParseError as err:
            raise ApiError(f"{path}: invalid XML") from err
        if root.tag.rsplit("}", 1)[-1] != "DoorParam":
            raise ApiError(f"{path}: unexpected XML response")
        for child in root:
            if child.tag.rsplit("}", 1)[-1] == "doorName" and child.text and child.text.strip():
                return child.text.strip()
        raise ApiError(f"{path}: missing doorName")

    def _page(self, key: str, default: int) -> int:
        top = ((self.caps.get(key) or {}).get(f"{'User' if key == 'user' else 'Card'}InfoSearchCond", {})
               .get("maxResults", {}).get("@max"))
        return max(1, min(int(top), 30)) if top else default

    async def work_status(self) -> dict | None:
        """Controller status; None on devices without AcsWorkStatus (e.g. door stations)."""
        try:
            return (await self._json("GET", "/ISAPI/AccessControl/AcsWorkStatus" + JSON))["AcsWorkStatus"]
        except ApiError:
            return None

    # ---- users -----------------------------------------------------------
    async def _search(self, kind: str, cond: dict, page: int) -> tuple[list[dict], int]:
        """kind: UserInfo | CardInfo. Returns (all matches, totalMatches)."""
        out: list[dict] = []
        pos = 0
        while True:
            body = {f"{kind}SearchCond": {"searchID": "ha", "searchResultPosition": pos,
                                          "maxResults": page, **cond}}
            res = (await self._json("POST", f"/ISAPI/AccessControl/{kind}/Search" + JSON, body))[f"{kind}Search"]
            batch = res.get(kind, [])
            out += batch
            pos += len(batch)
            try:
                total = int(res["totalMatches"])
            except (KeyError, TypeError, ValueError) as err:
                raise ApiError(f"{kind} search returned no valid totalMatches") from err
            if total < 0 or pos > total:
                raise ApiError(f"{kind} search returned inconsistent totalMatches")
            if not batch and pos < total:
                raise ApiError(f"{kind} search ended before all matches were returned")
            if pos >= total:
                return out, total

    async def users(self) -> list[dict]:
        return (await self._search("UserInfo", {}, self._page("user", 10)))[0]

    async def get_user(self, employee_no: str) -> dict | None:
        found, _ = await self._search("UserInfo", {"EmployeeNoList": [{"employeeNo": employee_no}]}, 1)
        if any(str(user.get("employeeNo")) != employee_no for user in found):
            raise ApiError("user search returned an unexpected employee number")
        return found[0] if found else None

    async def set_user(self, employee_no: str, name: str, doors: list[int], pin: str | None = None,
                       begin: str | None = None, end: str | None = None, enabled: bool = True,
                       room: str | None = None) -> None:
        caps = self.caps.get("user") or {}
        plan = caps.get("RightPlan", {})
        max_door = plan.get("doorNo", {}).get("@max")
        if max_door:
            doors = [d for d in doors if d <= int(max_door)]
        if not doors:
            raise ApiError("no valid door for this device")
        doors = doors[: int(plan.get("maxSize", len(doors)))]
        user: dict[str, Any] = {
            "employeeNo": employee_no, "name": name[: int(caps.get("name", {}).get("@max", 32))],
            "userType": "normal",
            "Valid": {"enable": enabled, "beginTime": begin or "2024-01-01T00:00:00",
                      "endTime": end or "2037-12-31T23:59:59", "timeType": "local"},
            "RightPlan": [{"doorNo": d, "planTemplateNo": "1"} for d in doors],
        }
        if not caps or "doorRight" in caps:
            user["doorRight"] = ",".join(str(d) for d in doors)
        if pin:
            if caps and "password" not in caps:
                raise ApiError("this device does not support PIN codes")
            user["password"] = pin
        if room:
            if caps and "roomNumber" not in caps:
                raise ApiError("this device does not support room numbers")
            user["roomNumber"] = int(room)
        action = "Modify" if await self.get_user(employee_no) else "Record"
        await self._json("PUT" if action == "Modify" else "POST",
                         f"/ISAPI/AccessControl/UserInfo/{action}" + JSON, {"UserInfo": user})

    async def delete_user(self, employee_no: str) -> None:
        body = {"UserInfoDelCond": {"EmployeeNoList": [{"employeeNo": employee_no}]}}
        await self._json("PUT", "/ISAPI/AccessControl/UserInfo/Delete" + JSON, body)

    async def update_panel_user(self, existing: dict, name: str, doors: list[int]) -> None:
        """Update selected fields while retaining supported device-specific settings."""
        caps = self.caps.get("user") or {}
        if not caps or any(key not in existing for key in ("employeeNo", "userType", "Valid")):
            raise ApiError("cannot safely update user: required settings or capabilities unavailable")
        user = {key: value for key, value in existing.items()
                if key in caps and key != "password"}
        for key in ("employeeNo", "userType", "Valid"):
            user[key] = existing[key]
        user["name"] = name
        if sorted(doors) != sorted(user_doors(existing)):
            if user_doors(existing) and not existing.get("RightPlan"):
                raise ApiError("cannot safely change doors: existing permission schedules unavailable")
            old_plans = {int(plan["doorNo"]): plan for plan in existing.get("RightPlan", [])}
            user["RightPlan"] = [old_plans.get(door, {"doorNo": door, "planTemplateNo": "1"}) for door in doors]
            if "doorRight" in caps:
                user["doorRight"] = ",".join(str(door) for door in doors)
        await self._json("PUT", "/ISAPI/AccessControl/UserInfo/Modify" + JSON, {"UserInfo": user})

    # ---- cards -----------------------------------------------------------
    async def cards(self, employee_no: str | None = None) -> list[dict]:
        cond = {"EmployeeNoList": [{"employeeNo": employee_no}]} if employee_no else {}
        found = (await self._search("CardInfo", cond, self._page("card", 5)))[0]
        if employee_no is not None and any(str(card.get("employeeNo")) != employee_no for card in found):
            raise ApiError("card search returned an unexpected employee number")
        return found

    async def card_total(self) -> int:
        return (await self._search("CardInfo", {}, 1))[1]

    async def add_card(self, employee_no: str, card_no: str) -> None:
        body = {"CardInfo": {"employeeNo": employee_no, "cardNo": card_no, "cardType": "normalCard"}}
        await self._json("POST", "/ISAPI/AccessControl/CardInfo/Record" + JSON, body)

    async def delete_card(self, card_no: str) -> None:
        body = {"CardInfoDelCond": {"CardNoList": [{"cardNo": card_no}]}}
        await self._json("PUT", "/ISAPI/AccessControl/CardInfo/Delete" + JSON, body)

    # ---- export / import -------------------------------------------------
    async def export_users(self, employee_nos: list[str] | None = None) -> list[dict]:
        """Portable user list. PINs are never returned by the device, so they are not exported."""
        by_user: dict[str, list[str]] = {}
        for c in await self.cards():
            by_user.setdefault(str(c.get("employeeNo")), []).append(c["cardNo"])
        out = []
        for u in await self.users():
            emp = u["employeeNo"]
            if employee_nos and emp not in employee_nos:
                continue
            valid = u.get("Valid", {})
            out.append({
                "employee_no": emp, "name": u.get("name", emp),
                "doors": user_doors(u),
                "valid_from": valid.get("beginTime"), "valid_to": valid.get("endTime"),
                "enabled": valid.get("enable", True),
                "room": str(u["roomNumber"]) if u.get("roomNumber") else None,
                "cards": by_user.get(emp, []),
            })
        return out

    async def import_users(self, users: list[dict]) -> dict[str, Any]:
        """Create/update users and their cards; per-item failures are reported, not raised."""
        done, errors = 0, []
        for u in users:
            emp = str(u["employee_no"])
            try:
                await self.set_user(emp, u["name"], [int(d) for d in u.get("doors") or [1]], u.get("pin"),
                                    u.get("valid_from"), u.get("valid_to"), u.get("enabled", True),
                                    u.get("room"))
                have = {c["cardNo"] for c in await self.cards(emp)}
                for card in u.get("cards") or []:
                    if str(card) in have:
                        continue
                    try:
                        await self.add_card(emp, str(card))
                    except ApiError as err:
                        errors.append(f"{emp} card {card}: {err}")
                done += 1
            except ApiError as err:
                errors.append(f"{emp}: {err}")
        return {"imported": done, "errors": errors}

    # ---- door ------------------------------------------------------------
    async def door_command(self, door: int, cmd: str) -> None:
        """cmd: open | close | alwaysOpen | alwaysClose"""
        xml = f"<RemoteControlDoor><cmd>{cmd}</cmd></RemoteControlDoor>"
        r = await self._request("PUT", f"/ISAPI/AccessControl/RemoteControl/door/{door}", content=xml,
                                headers={"Content-Type": "application/xml"})
        if r.status_code != 200:
            raise ApiError(f"door {door} {cmd} -> {r.status_code}")
        try:
            root = ET.fromstring(r.text)
        except ET.ParseError as err:
            raise ApiError(f"door {door} {cmd}: invalid XML response") from err
        fields = {child.tag.rsplit("}", 1)[-1]: (child.text or "").strip() for child in root}
        if root.tag.rsplit("}", 1)[-1] != "ResponseStatus" or fields.get("statusCode") != "1":
            raise ApiError(f"door {door} {cmd}: {fields.get('subStatusCode') or 'invalid response'}")

    # ---- events ----------------------------------------------------------
    async def alert_stream(self) -> AsyncIterator[Event]:
        """Yield events; raises on disconnect or if the device refuses the stream."""
        buf = ""
        async with self._http.stream(
            "GET", self.base + "/ISAPI/Event/notification/alertStream", auth=self._new_auth()
        ) as r:
            if r.status_code == 401:
                challenges = r.headers.get_list("www-authenticate")
                status = await _error_status(r)
                _LOGGER.warning(
                    "HTTP 401 from %s for GET /ISAPI/Event/notification/alertStream "
                    "(%s; %s)", self.host, _auth_diagnostics(r), status,
                )
                if ("authorization" in r.request.headers and not challenges
                        and status == "statusCode=4; subStatusCode=invalidOperation"):
                    raise StreamRejectedError(f"alertStream -> 401 ({status})")
                raise AuthError("alertStream")
            if r.status_code != 200:
                raise ApiError(f"alertStream -> {r.status_code} ({await _error_status(r)})")
            async for chunk in r.aiter_text():
                buf += chunk
                *parts, buf = re.split(r"--boundary[^\r\n]*\r?\n", buf)
                for part in parts:
                    m = re.match(r"\s*Content-Type:\s*([^\r\n]+)\r?\n(?:Content-Length:[^\r\n]*\r?\n)?\r?\n",
                                 part, re.I)
                    if not m:
                        continue
                    try:
                        ev = parse_body(part[m.end():], m.group(1), self.host)
                    except Exception:  # a malformed message must not kill the stream
                        _LOGGER.debug("unparsable event from %s", self.host, exc_info=True)
                        continue
                    if ev:
                        yield ev
