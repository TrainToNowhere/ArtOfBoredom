"""Client for the daemon socket: one connection per call, newline-delimited JSON."""

import json
import socket
from collections.abc import Mapping
from pathlib import Path
from typing import Any


class DaemonUnavailable(Exception):
    """The daemon socket is missing, refuses connections, or did not answer in time."""


class DaemonError(Exception):
    """The daemon answered with an error."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message


class DaemonClient:
    def __init__(self, socket_path: Path, timeout_s: float) -> None:
        self._path = socket_path
        self._timeout_s = timeout_s

    def call(self, op: str, args: Mapping[str, Any], ctx: Mapping[str, Any] | None = None) -> Any:
        request = json.dumps({"op": op, "args": args, "ctx": ctx}).encode("utf-8") + b"\n"
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
                sock.settimeout(self._timeout_s)
                sock.connect(str(self._path))
                sock.sendall(request)
                with sock.makefile("rb") as reader:
                    line = reader.readline()
        except OSError as exc:  # missing socket, refusal, reset, timeout
            raise DaemonUnavailable(type(exc).__name__) from exc
        if not line.endswith(b"\n"):
            raise DaemonUnavailable("connection closed without a complete answer")
        try:
            response = json.loads(line)
            if response["ok"] is True:
                return response["result"]
            error = response["error"]
            code, message = str(error["code"]), str(error["message"])
        except (ValueError, KeyError, TypeError) as exc:
            raise DaemonError("internal", "malformed response") from exc
        raise DaemonError(code, message)
