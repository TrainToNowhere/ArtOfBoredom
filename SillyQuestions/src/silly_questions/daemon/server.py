"""The memory daemon: a Unix-socket server in front of one worker thread that owns the SQLite connection.

Wire protocol: newline-delimited JSON. Request ``{"op", "args", "ctx"}``, response ``{"ok": true, "result"}`` or
``{"ok": false, "error": {"code", "message"}}`` with codes ``rejected``, ``invalid``, ``unavailable`` and ``internal``.
Clients are served concurrently, but every operation runs on the single worker in arrival order (single writer).
A write whose hook report has not arrived yet (``AwaitingReport``) is queued again for up to ``REPORT_WAIT_S`` after the
request arrived, then rejected (see ``operations``, write authorization).
Logs contain op names, timings and error classes only, never request content.
"""

import contextlib
import json
import logging
import os
import socket
import socketserver
import stat
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from silly_questions.config import Settings
from silly_questions.daemon.backup import backup
from silly_questions.daemon.operations import AwaitingReport, InvalidRequest, MemoryOperations
from silly_questions.retrieval.models import Embedder, Reranker
from silly_questions.store.db import open_store
from silly_questions.write.service import WriteRejected

MAX_REQUEST_BYTES = 1 << 20
BACKUP_INTERVAL_S = 24 * 60 * 60.0
CONNECTION_IDLE_S = 600.0
REPORT_WAIT_S = 0.2  # the PreToolUse report was observed 5-8 ms before the MCP call (findings S9)
_REPORT_POLL_S = 0.01
_PROBE_TIMEOUT_S = 1.0
_POLL_INTERVAL_S = 0.05

log = logging.getLogger("silly_questions.daemon")


class DaemonAlreadyRunning(RuntimeError):
    """Another daemon answers on the socket."""


@dataclass(frozen=True)
class DaemonHandle:
    socket_path: Path
    stop: Callable[[], None]


def ensure_data_dir(data_dir: Path) -> None:
    """Create the data directory (owner only) if it does not exist."""
    data_dir.mkdir(mode=0o700, parents=True, exist_ok=True)


def _clear_stale_socket(path: Path) -> None:
    try:
        mode = path.lstat().st_mode
    except FileNotFoundError:
        return
    if not stat.S_ISSOCK(mode):
        raise DaemonAlreadyRunning(f"{path} exists and is not a socket")
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as probe:
        probe.settimeout(_PROBE_TIMEOUT_S)
        try:
            probe.connect(str(path))
        except (ConnectionRefusedError, FileNotFoundError):
            path.unlink(missing_ok=True)  # nobody listens: stale file of a dead daemon
            return
        except OSError as exc:  # e.g. timeout: something is there but busy
            raise DaemonAlreadyRunning(f"cannot probe {path}: {type(exc).__name__}") from exc
    raise DaemonAlreadyRunning(f"a daemon already answers on {path}")


class _Server(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = False
    block_on_close = True  # server_close() joins the connection threads
    request_queue_size = 128

    def __init__(self, path: Path, executor: ThreadPoolExecutor, ops: MemoryOperations) -> None:
        self.executor = executor
        self.ops = ops
        self._lock = threading.Lock()
        self._active: set[socket.socket] = set()
        self._closing = False
        previous = os.umask(0o177)  # the socket is created 0600
        try:
            super().__init__(str(path), _Handler)
        finally:
            os.umask(previous)
        os.chmod(path, 0o600)

    def track(self, connection: socket.socket) -> bool:
        with self._lock:
            if self._closing:
                return False
            self._active.add(connection)
            return True

    def untrack(self, connection: socket.socket) -> None:
        with self._lock:
            self._active.discard(connection)

    def disconnect_clients(self) -> None:
        with self._lock:
            self._closing = True
            active = list(self._active)
        for connection in active:
            with contextlib.suppress(OSError):  # already closed by the peer
                connection.shutdown(socket.SHUT_RDWR)

    def process(self, line: bytes) -> dict[str, Any]:
        started = time.monotonic()
        op = "?"
        try:
            op, args, ctx = _parse(line)
            result = self._run(op, args, ctx, started + REPORT_WAIT_S)
            response: dict[str, Any] = {"ok": True, "result": result}
        except InvalidRequest as exc:
            response = _error("invalid", str(exc))
        except WriteRejected as exc:
            response = _error("rejected", exc.reason)
        except Exception as exc:
            response = _error("internal", type(exc).__name__)
        status = "ok" if response["ok"] else response["error"]["code"]
        log.info("op=%s status=%s ms=%d", op, status, (time.monotonic() - started) * 1000)
        return response

    def _run(self, op: str, args: dict[str, Any], ctx: dict[str, Any] | None, report_deadline: float) -> Any:
        """Run ``op`` on the worker; retry while its hook report is awaited. The wait happens here, not on the worker,
        because the worker must stay free to accept the very report it waits for."""
        while True:
            try:
                return self.executor.submit(self.ops.handle, op, args, ctx).result()
            except AwaitingReport:
                if time.monotonic() >= report_deadline:
                    raise
                time.sleep(_REPORT_POLL_S)


def _error(code: str, message: str) -> dict[str, Any]:
    return {"ok": False, "error": {"code": code, "message": message}}


def _parse(line: bytes) -> tuple[str, dict[str, Any], dict[str, Any] | None]:
    try:
        request = json.loads(line)
    except (ValueError, RecursionError) as exc:
        raise InvalidRequest("request is not valid JSON") from exc
    if not isinstance(request, dict) or not set(request) <= {"op", "args", "ctx"}:
        raise InvalidRequest("request must be an object with op, args and ctx")
    op, args, ctx = request.get("op"), request.get("args", {}), request.get("ctx")
    if not isinstance(op, str) or not isinstance(args, dict) or not (ctx is None or isinstance(ctx, dict)):
        raise InvalidRequest("op must be a string, args an object and ctx an object or null")
    return op, args, ctx


class _Handler(socketserver.StreamRequestHandler):
    timeout = CONNECTION_IDLE_S
    server: _Server

    def handle(self) -> None:
        if not self.server.track(self.request):
            return
        try:
            while self._serve_one():
                pass
        finally:
            self.server.untrack(self.request)

    def _serve_one(self) -> bool:
        """Answer one request line; False when the connection is done."""
        try:
            line = self.rfile.readline(MAX_REQUEST_BYTES + 2)
        except OSError:  # idle timeout or reset
            return False
        if len(line) > MAX_REQUEST_BYTES + 1:  # cannot resynchronise after an oversized line
            self._send(_error("invalid", "request line exceeds 1 MiB"))
            return False
        if not line.endswith(b"\n"):
            return False  # the peer closed in the middle of a request
        return self._send(self.server.process(line))

    def _send(self, response: dict[str, Any]) -> bool:
        try:
            self.wfile.write(json.dumps(response).encode("utf-8") + b"\n")
        except OSError:
            return False
        return True


def start_daemon(settings: Settings, *, embedder: Embedder, reranker: Reranker) -> DaemonHandle:
    """Start the daemon in background threads. Raises ``ValueError`` on a vector-size mismatch and
    ``DaemonAlreadyRunning`` if another daemon answers on the socket."""
    if embedder.dim != settings.vector_dim:
        raise ValueError(f"embedder dim {embedder.dim} does not match SQ_VECTOR_DIM {settings.vector_dim}")
    ensure_data_dir(settings.data_dir)
    _clear_stale_socket(settings.socket_path)
    executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="sq-worker")
    conn = executor.submit(
        open_store, settings.main_db, settings.quarantine_db, vector_dim=settings.vector_dim
    ).result()
    try:
        ops = MemoryOperations(
            conn,
            settings,
            embedder=embedder,
            reranker=reranker,
            clock=lambda: datetime.now(UTC),
            monotonic=time.monotonic,
        )
        server = _Server(settings.socket_path, executor, ops)
    except BaseException:
        executor.submit(conn.close).result()
        executor.shutdown(wait=True)
        raise
    stopping = threading.Event()
    stop_lock = threading.Lock()

    def run_backup() -> None:
        executor.submit(backup, conn, settings.backup_dir, settings.backup_keep).result()

    def backup_daily() -> None:
        while not stopping.wait(BACKUP_INTERVAL_S):
            try:
                run_backup()
            except Exception as exc:
                log.warning("op=backup status=failed error=%s", type(exc).__name__)

    serve_thread = threading.Thread(
        target=server.serve_forever, kwargs={"poll_interval": _POLL_INTERVAL_S}, name="sq-accept"
    )
    backup_thread = threading.Thread(target=backup_daily, name="sq-backup")
    serve_thread.start()
    backup_thread.start()
    stopped = False

    def stop() -> None:
        nonlocal stopped
        with stop_lock:
            if stopped:
                return
            stopped = True
        stopping.set()
        backup_thread.join()
        server.shutdown()
        serve_thread.join()
        server.disconnect_clients()
        server.server_close()
        try:
            run_backup()
        except Exception as exc:
            log.warning("op=backup status=failed error=%s", type(exc).__name__)
        executor.submit(conn.close).result()
        executor.shutdown(wait=True)
        settings.socket_path.unlink(missing_ok=True)
        log.info("op=stop status=ok")

    return DaemonHandle(settings.socket_path, stop)


def serve(settings: Settings, embedder: Embedder, reranker: Reranker, stop: threading.Event) -> None:
    """Run a daemon with a pid file until ``stop`` is set, then shut down cleanly."""
    handle = start_daemon(settings, embedder=embedder, reranker=reranker)
    pid_file = settings.data_dir / "daemon.pid"
    try:
        descriptor = os.open(pid_file, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(descriptor, "w") as handle_file:
            handle_file.write(f"{os.getpid()}\n")
        log.info("op=start status=ok")
        stop.wait()
    finally:
        handle.stop()
        pid_file.unlink(missing_ok=True)
