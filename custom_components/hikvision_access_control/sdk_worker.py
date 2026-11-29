"""Isolated HCNetSDK event listener. Credentials arrive only over stdin."""
from __future__ import annotations

import ctypes as c
import json
import os
from pathlib import Path
import queue
import sys
import threading

from sdk_events import decode_alarm


class SdkError(Exception):
    def __init__(self, operation: str, code: int):
        self.operation = operation
        self.code = code
        super().__init__(f"{operation}: SDK error {code}")


class SdkPath(c.Structure):
    _fields_ = [("path", c.c_char * 256), ("reserved", c.c_ubyte * 128)]


class AlarmParams(c.Structure):
    _fields_ = [
        ("size", c.c_uint32), ("level", c.c_uint8), ("alarm_info_type", c.c_uint8),
        ("ret_alarm_type", c.c_uint8), ("ret_device_version", c.c_uint8),
        ("ret_vqd_type", c.c_uint8), ("face_detection", c.c_uint8),
        ("support", c.c_uint8), ("broken_net_http", c.c_uint8),
        ("task_no", c.c_uint16), ("deploy_type", c.c_uint8),
        ("subscription", c.c_uint8), ("reserved", c.c_uint8 * 2),
        ("alarm_type_url", c.c_uint8), ("custom_control", c.c_uint8),
    ]


CALLBACK = c.CFUNCTYPE(c.c_int, c.c_int32, c.c_void_p, c.c_void_p, c.c_uint32, c.c_void_p)
EXCEPTION_CALLBACK = c.CFUNCTYPE(None, c.c_uint32, c.c_int32, c.c_int32, c.c_void_p)


def _function(lib, name, args, result):
    func = getattr(lib, name)
    func.argtypes = args
    func.restype = result
    return func


def run(config: dict) -> None:
    root = Path(config["library_dir"]).resolve()
    lib = c.CDLL(str(root / "libhcnetsdk.so"))
    get_error = _function(lib, "NET_DVR_GetLastError", [], c.c_uint32)
    version = _function(lib, "NET_DVR_GetSDKBuildVersion", [], c.c_uint32)
    set_config = _function(lib, "NET_DVR_SetSDKInitCfg", [c.c_int, c.c_void_p], c.c_int)
    init = _function(lib, "NET_DVR_Init", [], c.c_int)
    cleanup = _function(lib, "NET_DVR_Cleanup", [], c.c_int)
    login = _function(lib, "NET_DVR_Login_V30",
                      [c.c_char_p, c.c_uint16, c.c_char_p, c.c_char_p, c.c_void_p], c.c_int32)
    logout = _function(lib, "NET_DVR_Logout", [c.c_int32], c.c_int)
    arm = _function(lib, "NET_DVR_SetupAlarmChan_V41", [c.c_int32, c.POINTER(AlarmParams)], c.c_int32)
    disarm = _function(lib, "NET_DVR_CloseAlarmChan_V30", [c.c_int32], c.c_int)
    set_callback = _function(lib, "NET_DVR_SetDVRMessageCallBack_V31", [CALLBACK, c.c_void_p], c.c_int)
    set_exception = _function(lib, "NET_DVR_SetExceptionCallBack_V30",
                              [c.c_uint32, c.c_void_p, EXCEPTION_CALLBACK, c.c_void_p], c.c_int)
    set_connect = _function(lib, "NET_DVR_SetConnectTime", [c.c_uint32, c.c_uint32], c.c_int)
    set_reconnect = _function(lib, "NET_DVR_SetReconnect", [c.c_uint32, c.c_int], c.c_int)

    def check(result, operation):
        if not result:
            raise SdkError(operation, get_error())

    path = SdkPath()
    path.path = os.fsencode(root)
    check(set_config(2, c.byref(path)), "set SDK path")
    for kind, filename in ((3, "libcrypto.so.3"), (4, "libssl.so.3")):
        value = c.create_string_buffer(os.fsencode(root / filename))
        check(set_config(kind, value), f"set {filename}")
    check(init(), "initialize")
    sdk_version = version()
    if sdk_version != 0x06010B28:
        cleanup()
        raise SdkError("unsupported SDK version", sdk_version)
    user_id = alarm_id = -1
    messages: queue.Queue[dict] = queue.Queue()
    stop = threading.Event()
    ignored: set[int] = set()

    @CALLBACK
    def on_alarm(command, _source, data, length, _user):
        try:
            if command in (0x1132, 0x1133, 0x4000, 0x5002):
                if not data or length > 1024 * 1024:
                    raise ValueError(f"invalid alarm buffer length {length}")
                event = decode_alarm(command, c.string_at(data, length))
                if event:
                    messages.put({"kind": "event", "event": event})
            elif command not in ignored:
                ignored.add(command)
                messages.put({"kind": "warning", "message": f"SDK alarm command {command:#x} is not decoded"})
        except (ValueError, UnicodeError, OverflowError) as err:
            messages.put({"kind": "warning", "message": f"Invalid SDK alarm: {err}"})
        return 1

    @EXCEPTION_CALLBACK
    def on_exception(kind, _user_id, _handle, _user):
        if kind == 0x8044:
            messages.put({"kind": "error", "operation": "relogin", "code": kind})
            stop.set()
        else:
            messages.put({"kind": "warning", "message": f"SDK connection exception {kind:#x}"})
        if kind == 0x8046:
            stop.set()

    def read_stop():
        sys.stdin.read()
        stop.set()

    try:
        check(set_connect(5000, 1), "configure timeout")
        check(set_reconnect(30000, 1), "configure reconnect")
        check(set_callback(on_alarm, None), "register alarm callback")
        check(set_exception(0, None, on_exception, None), "register exception callback")
        device_info = c.create_string_buffer(1024)
        user_id = login(config["host"].encode(), int(config["port"]),
                        config["username"].encode(), config["password"].encode(), device_info)
        if user_id < 0:
            raise SdkError("login", get_error())
        params = AlarmParams()
        params.size = c.sizeof(params)
        params.level = 1
        params.deploy_type = 1
        alarm_id = arm(user_id, c.byref(params))
        if alarm_id < 0:
            raise SdkError("arm", get_error())
        print(json.dumps({"kind": "ready"}), flush=True)
        threading.Thread(target=read_stop, daemon=True).start()
        while not stop.is_set():
            try:
                message = messages.get(timeout=0.5)
            except queue.Empty:
                continue
            print(json.dumps(message, ensure_ascii=True), flush=True)
        while not messages.empty():
            print(json.dumps(messages.get_nowait(), ensure_ascii=True), flush=True)
    finally:
        if alarm_id >= 0 and not disarm(alarm_id):
            print(json.dumps({"kind": "warning", "message": f"SDK disarm failed: {get_error()}"}), flush=True)
        if user_id >= 0 and not logout(user_id):
            print(json.dumps({"kind": "warning", "message": f"SDK logout failed: {get_error()}"}), flush=True)
        if not cleanup():
            print(json.dumps({"kind": "warning", "message": f"SDK cleanup failed: {get_error()}"}), flush=True)


def main() -> int:
    try:
        config = json.loads(sys.stdin.readline())
        run(config)
    except SdkError as err:
        print(json.dumps({"kind": "error", "operation": err.operation, "code": err.code}), flush=True)
        return 2
    except (OSError, ValueError, KeyError, TypeError) as err:
        print(json.dumps({"kind": "error", "operation": "worker", "message": str(err)}), flush=True)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
