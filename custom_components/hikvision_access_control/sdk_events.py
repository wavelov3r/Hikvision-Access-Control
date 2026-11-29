"""Decode selected HCNetSDK 6.1.11.40 alarm messages."""
from __future__ import annotations

import ctypes as c
from datetime import datetime
from typing import Any

BYTE = c.c_uint8
WORD = c.c_uint16
DWORD = c.c_uint32


class Time(c.Structure):
    _fields_ = [(name, DWORD) for name in ("year", "month", "day", "hour", "minute", "second")]


class TimeEx(c.Structure):
    _fields_ = [
        ("year", WORD), ("month", BYTE), ("day", BYTE), ("hour", BYTE),
        ("minute", BYTE), ("second", BYTE), ("reserved", BYTE),
    ]


class Unlock(c.Structure):
    _fields_ = [
        ("unlock_type", BYTE), ("reserved1", BYTE * 3), ("source", BYTE * 32),
        ("image_length", DWORD), ("image", c.c_void_p), ("card_user_id", DWORD),
        ("floor", c.c_int16), ("room", WORD), ("lock_id", WORD),
        ("reserved2", BYTE * 2), ("lock_name", BYTE * 32),
        ("employee_no", BYTE * 32), ("mask", BYTE), ("reserved3", BYTE * 135),
    ]


class Auth(c.Structure):
    _fields_ = [
        ("result", BYTE), ("auth_type", BYTE), ("reserved1", BYTE * 2),
        ("card", BYTE * 32), ("image_length", DWORD), ("image", c.c_void_p),
        ("employee_no", BYTE * 32), ("reserved2", BYTE * 180),
    ]


class IntercomData(c.Union):
    _fields_ = [("raw", BYTE * 256), ("unlock", Unlock), ("auth", Auth)]


class Intercom(c.Structure):
    _fields_ = [
        ("size", DWORD), ("time", TimeEx), ("device_number", BYTE * 32),
        ("event_type", BYTE), ("picture_type", BYTE), ("reserved1", BYTE * 2),
        ("data", IntercomData), ("iot_channel", DWORD), ("reserved2", BYTE * 252),
    ]


class ZoneAlarm(c.Structure):
    _fields_ = [("name", BYTE * 32), ("index", DWORD), ("kind", BYTE), ("reserved", BYTE * 219)]


class AlarmData(c.Union):
    _fields_ = [("raw", BYTE * 256), ("zone", ZoneAlarm)]


class AlarmV30(c.Structure):
    _fields_ = [
        ("kind", DWORD), ("input", DWORD), ("outputs", BYTE * 96),
        ("related", BYTE * 64), ("channels", BYTE * 64), ("disks", BYTE * 33),
    ]


class IntercomAlarm(c.Structure):
    _fields_ = [
        ("size", DWORD), ("time", TimeEx), ("device_number", BYTE * 32),
        ("alarm_type", BYTE), ("reserved1", BYTE * 3), ("data", AlarmData),
        ("lock_id", WORD), ("reserved2", BYTE * 2), ("iot_channel", DWORD),
        ("reserved3", BYTE * 248),
    ]


class AcsEvent(c.Structure):
    _fields_ = [
        ("size", DWORD), ("card", BYTE * 32), ("card_type", BYTE),
        ("allow_list", BYTE), ("report_channel", BYTE), ("reader_kind", BYTE),
        ("reader", DWORD), ("door", DWORD), ("verify", DWORD),
        ("alarm_in", DWORD), ("alarm_out", DWORD), ("case_sensor", DWORD),
        ("rs485", DWORD), ("group", DWORD), ("access_channel", WORD),
        ("device_no", BYTE), ("controller_no", BYTE), ("employee", DWORD),
        ("controller_id", WORD), ("internet_access", BYTE), ("type", BYTE),
        ("mac", BYTE * 6), ("swipe_type", BYTE), ("mask", BYTE),
        ("serial", DWORD), ("channel_controller", BYTE), ("lamp", BYTE),
        ("adaptor", BYTE), ("emitter", BYTE), ("helmet", BYTE), ("reserved", BYTE * 3),
    ]


class AcsAlarm(c.Structure):
    _fields_ = [
        ("size", DWORD), ("major", DWORD), ("minor", DWORD), ("time", Time),
        ("net_user", BYTE * 16), ("remote_ip", BYTE * 144), ("event", AcsEvent),
        ("picture_length", DWORD), ("picture", c.c_void_p), ("inductive_type", WORD),
        ("picture_type", BYTE), ("reserved1", BYTE), ("iot_channel", DWORD),
        ("extend", c.c_void_p), ("has_extend", BYTE), ("time_type", BYTE),
        ("reserved2", BYTE), ("has_extend_v20", BYTE), ("extend_v20", c.c_void_p),
        ("reserved3", BYTE * 4),
    ]


def _text(value: Any, errors: str = "strict") -> str:
    return bytes(value).split(b"\0", 1)[0].decode("utf-8", errors)


def _time(value: Time | TimeEx) -> str:
    try:
        return datetime(value.year, value.month, value.day, value.hour, value.minute, value.second).isoformat()
    except ValueError:
        return ""


def decode_alarm(command: int, payload: bytes) -> dict[str, Any] | None:
    """Decode only complete, known structures; do not dereference picture pointers."""
    if command == 0x1132:
        if len(payload) < c.sizeof(Intercom):
            raise ValueError("truncated video intercom alarm")
        event = Intercom.from_buffer_copy(payload)
        if not c.sizeof(Intercom) <= event.size <= len(payload):
            raise ValueError("invalid video intercom structure size")
        kind = event.event_type
        detail: dict[str, Any] = {"sdkEventType": kind}
        if kind == 1:
            unlock = event.data.unlock
            detail.update(unlockType=unlock.unlock_type, lockId=unlock.lock_id)
            if unlock.card_user_id:
                detail["cardUserId"] = unlock.card_user_id
            employee = _text(unlock.employee_no, "replace")
            if unlock.unlock_type == 3:
                detail["cardNo"] = _text(unlock.source) or None
                detail["employeeNoString"] = employee or None
            else:
                # The SDK documents this field as card number or phone/account for some unlock
                # types and as device number otherwise: kept as is for diagnostics.
                source = _text(unlock.source, "replace")
                if source:
                    detail["controlSource"] = source
                if employee:
                    detail["employeeNoString"] = employee
        elif kind == 5:
            detail["cardNo"] = _text(event.data.raw[:32]) or None
        elif kind == 3:
            auth = event.data.auth
            detail.update(authResult=auth.result, authType=auth.auth_type,
                          cardNo=_text(auth.card) or None,
                          employeeNoString=_text(auth.employee_no) or None)
        elif kind == 6:
            detail["cardNo"] = _text(event.data.raw[:32]) or None
        elif kind == 8:
            detail["magneticDoorStatus"] = event.data.raw[0]
        return {"type": "VideoIntercomEvent", "timestamp": _time(event.time), "detail": detail}
    if command == 0x4000:
        if len(payload) < c.sizeof(AlarmV30):
            raise ValueError("truncated general alarm")
        alarm = AlarmV30.from_buffer_copy(payload[:c.sizeof(AlarmV30)])
        detail = {"sdkAlarmType": alarm.kind, "inputNumber": alarm.input}
        channels = [index + 1 for index, flag in enumerate(alarm.channels) if flag]
        if channels:
            detail["channels"] = channels
        return {"type": "GeneralAlarm", "timestamp": "", "detail": detail}
    if command == 0x1133:
        if len(payload) < c.sizeof(IntercomAlarm):
            raise ValueError("truncated video intercom alarm")
        alarm = IntercomAlarm.from_buffer_copy(payload)
        if not c.sizeof(IntercomAlarm) <= alarm.size <= len(payload):
            raise ValueError("invalid video intercom alarm structure size")
        detail = {"sdkAlarmType": alarm.alarm_type, "lockId": alarm.lock_id}
        number = _text(alarm.device_number, "replace")
        if number:
            detail["deviceNumber"] = number
        if alarm.alarm_type == 1:
            zone = alarm.data.zone
            detail.update(zoneName=_text(zone.name, "replace") or None,
                          zoneIndex=zone.index, zoneType=zone.kind)
        return {"type": "VideoIntercomAlarm", "timestamp": _time(alarm.time), "detail": detail}
    if command == 0x5002:
        if len(payload) < c.sizeof(AcsAlarm):
            raise ValueError("truncated access control alarm")
        alarm = AcsAlarm.from_buffer_copy(payload)
        if not c.sizeof(AcsAlarm) <= alarm.size <= len(payload) or alarm.event.size < c.sizeof(AcsEvent):
            raise ValueError("invalid access control structure size")
        info = alarm.event
        detail = {
            "majorEventType": alarm.major, "subEventType": alarm.minor,
            "cardNo": _text(info.card) or None, "cardReaderNo": info.reader or None,
            "doorNo": info.door or None, "employeeNo": info.employee or None,
            "serialNo": info.serial or None,
        }
        timestamp = _time(alarm.time)
        if timestamp and alarm.time_type == 1:
            timestamp += "+00:00"
        return {"type": "AccessControllerEvent", "timestamp": timestamp, "detail": detail}
    return None
