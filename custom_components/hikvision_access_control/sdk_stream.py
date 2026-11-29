"""Run one native SDK listener per device in a separate process."""
from __future__ import annotations

import asyncio
from contextlib import suppress
import json
import logging
import os
from pathlib import Path
import platform
import sys
from typing import AsyncIterator

from .events import Event

_LOGGER = logging.getLogger(__name__)
_ROOT = Path(__file__).parent
SDK_DIR = _ROOT / "lib-amd64-6.1.11.40"
RUNTIME_DIR = _ROOT / "runtime-glibc"
_AUTH_ERRORS = {1, 26, 47, 153, 190, 834, 835, 1133, 2160, 2163}


class SdkStreamError(Exception):
    def __init__(self, message: str, *, retry: bool = True):
        super().__init__(message)
        self.retry = retry


def sdk_supported() -> bool:
    return platform.system() == "Linux" and platform.machine().lower() in ("x86_64", "amd64")


def _host_has_glibc() -> bool:
    return any(Path(p).exists() for p in (
        "/lib64/ld-linux-x86-64.so.2", "/lib/x86_64-linux-gnu/ld-linux-x86-64.so.2",
    ))


def _worker_launch() -> tuple[list[str], dict[str, str]]:
    """Interpreter command and environment for the worker.

    The SDK is built for glibc. On musl hosts (Home Assistant OS containers) the worker runs
    in the bundled glibc runtime, started through its own dynamic loader.
    """
    libs = [str(SDK_DIR), str(SDK_DIR / "HCNetSDKCom")]
    env = {k: v for k, v in os.environ.items() if not k.startswith(("PYTHON", "LD_"))}
    loader = RUNTIME_DIR / "lib" / "ld-linux-x86-64.so.2"
    python = RUNTIME_DIR / "python" / "bin" / "python3.12"
    if _host_has_glibc() or not (loader.is_file() and python.is_file()):
        env["LD_LIBRARY_PATH"] = os.pathsep.join(libs)
        return [sys.executable, "-u"], env
    if not os.access(loader, os.X_OK):
        try:
            loader.chmod(0o755)
        except OSError as err:
            raise SdkStreamError(f"glibc runtime is not executable: {err}", retry=False) from err
    library_path = os.pathsep.join([str(RUNTIME_DIR / "lib"), *libs])
    env["LD_LIBRARY_PATH"] = library_path
    return [str(loader), "--library-path", library_path, str(python), "-E", "-s", "-B", "-u"], env


async def listen(host: str, port: int, username: str, password: str) -> AsyncIterator[Event]:
    if not sdk_supported():
        raise SdkStreamError("SDK 6.1.11.40 is available only for Linux x86_64", retry=False)
    if not (SDK_DIR / "libhcnetsdk.so").is_file():
        raise SdkStreamError("SDK library is missing", retry=False)
    command, env = _worker_launch()
    process = await asyncio.create_subprocess_exec(
        *command, str(_ROOT / "sdk_worker.py"),
        stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE, env=env,
    )
    assert process.stdin is not None and process.stdout is not None and process.stderr is not None

    async def drain_stderr() -> None:
        while await process.stderr.read(4096):
            _LOGGER.warning("SDK worker for %s wrote diagnostics to stderr", host)

    stderr_task = asyncio.create_task(drain_stderr())
    try:
        config = {"library_dir": str(SDK_DIR), "host": host, "port": port,
                  "username": username, "password": password}
        process.stdin.write((json.dumps(config) + "\n").encode())
        await process.stdin.drain()
        deadline = asyncio.get_running_loop().time() + 30
        ready = False
        while True:
            if ready:
                line = await process.stdout.readline()
            else:
                try:
                    line = await asyncio.wait_for(
                        process.stdout.readline(), max(0, deadline - asyncio.get_running_loop().time())
                    )
                except asyncio.TimeoutError as err:
                    raise SdkStreamError("SDK listener startup timed out") from err
            if not line:
                break
            try:
                message = json.loads(line)
            except (ValueError, UnicodeDecodeError):
                _LOGGER.warning("SDK worker for %s emitted an invalid message", host)
                continue
            kind = message.get("kind")
            if kind == "ready":
                ready = True
                _LOGGER.info("SDK event listener connected to %s", host)
            elif kind == "warning":
                _LOGGER.warning("SDK %s: %s", host, message.get("message"))
            elif kind == "error":
                operation = message.get("operation")
                code = message.get("code")
                raise SdkStreamError(
                    f"{operation}: SDK error {code}" if code is not None else f"{operation}: {message.get('message')}",
                    retry=not (
                        operation in ("relogin", "unsupported SDK version")
                        or (operation == "login" and code in _AUTH_ERRORS)
                    ),
                )
            elif kind == "event":
                data = message["event"]
                yield Event(device=host, event_type=data["type"], timestamp=data["timestamp"],
                            detail=data["detail"])
        raise SdkStreamError(f"SDK worker exited ({await process.wait()})")
    finally:
        process.stdin.close()
        with suppress(BrokenPipeError, ConnectionResetError):
            await process.stdin.wait_closed()
        try:
            await asyncio.wait_for(process.wait(), 10)
        except asyncio.TimeoutError:
            process.kill()
            await process.wait()
        await stderr_task
