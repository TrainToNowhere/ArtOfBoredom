import json
import os
import socket
import sqlite3
import stat
import threading
import time
from collections.abc import Callable, Iterator, Sequence
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from silly_questions.config import load_settings
from silly_questions.daemon import operations as operations_module
from silly_questions.daemon import server as server_module
from silly_questions.daemon.backup import backup
from silly_questions.daemon.client import DaemonClient, DaemonError, DaemonUnavailable
from silly_questions.daemon.operations import InvalidRequest, MemoryOperations
from silly_questions.daemon.server import DaemonAlreadyRunning, DaemonHandle, serve, start_daemon
from silly_questions.retrieval.fakes import FakeEmbedder, FakeReranker
from silly_questions.store.db import open_store
from silly_questions.write.service import WriteContext

CTX = {"actor": "memory", "occasion": "case:c0", "justification": "integration test", "evidence": []}


@pytest.fixture
def daemon(tmp_path: Path) -> Iterator[DaemonHandle]:
    settings = load_settings({"SQ_DATA_DIR": str(tmp_path), "SQ_VECTOR_DIM": "8"})
    h = start_daemon(settings, embedder=FakeEmbedder(dim=8), reranker=FakeReranker())
    yield h
    h.stop()


def client(h: DaemonHandle) -> DaemonClient:
    return DaemonClient(h.socket_path, timeout_s=2.0)


def test_health_and_socket_permissions(daemon: DaemonHandle) -> None:
    assert client(daemon).call("health", {})["status"] == "ok"
    assert stat.S_IMODE(os.stat(daemon.socket_path).st_mode) == 0o600


def test_rejected_write_maps_to_error_code(daemon: DaemonHandle) -> None:
    with pytest.raises(DaemonError) as e:
        client(daemon).call(
            "create_source", {"kind": "own_execution", "location": "x", "trust": "high"}, {**CTX, "justification": ""}
        )
    assert e.value.code == "rejected"


def test_parallel_writes_are_serialised(daemon: DaemonHandle) -> None:
    errors: list[Exception] = []

    def write(i: int) -> None:
        try:
            client(daemon).call("create_source", {"kind": "own_execution", "location": f"s{i}", "trust": "high"}, CTX)
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=write, args=(i,)) for i in range(10)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []


def test_unavailable_daemon_fails_fast(tmp_path: Path) -> None:
    with pytest.raises(DaemonUnavailable):
        DaemonClient(tmp_path / "missing.sock", timeout_s=0.5).call("health", {})


def test_hint_is_silent_on_empty_store(daemon: DaemonHandle) -> None:
    assert client(daemon).call("hint", {"session_id": "s", "prompt": "how do I log in?"})["text"] is None


def test_search_finds_written_question_via_alias(daemon: DaemonHandle) -> None:
    c = client(daemon)
    q = c.call(
        "create_question",
        {
            "template": "Which authentication does {api} require?",
            "params_schema": {},
            "categories": [],
            "volatile": False,
            "why_no_existing": "empty store",
        },
        CTX,
    )
    c.call(
        "map_alias", {"phrasing": "billing api login", "question_id": q, "mapped_by": "memory", "confidence": 0.9}, CTX
    )
    items = c.call("search", {"question": "billing api login", "context": {}, "limit": 5})["items"]
    assert items[0]["question_id"] == q


def test_report_due_after_memory_use_until_case_recorded(daemon: DaemonHandle) -> None:
    c = client(daemon)
    c.call(
        "report_tool_call",
        {
            "session_id": "s",
            "agent_type": "memory",
            "tool": "mcp__silly_questions__search",
            "phase": "post",
            "ok": True,
        },
    )
    assert c.call("report_due", {"session_id": "s"})["due"] is True
    assert c.call("report_due", {"session_id": "s"})["due"] is False  # reminder already issued
    c.call(
        "record_case",
        {
            "task": "t",
            "language": "en",
            "decomposition": [],
            "success_criterion": None,
            "criterion_set_at": None,
            "verifiability": "none",
            "outcome": "success",
            "verification": "self",
            "raw_capture_ids": [],
            "categories": [],
        },
        {**CTX, "session_id": "s"},
    )
    assert c.call("report_due", {"session_id": "s"})["due"] is False


def test_backup_creates_openable_copy_and_rotates(tmp_path: Path) -> None:
    conn = open_store(tmp_path / "m.db", tmp_path / "q.db", vector_dim=4)
    for _ in range(3):
        backup(conn, tmp_path / "backups", keep=2)
    assert len(list((tmp_path / "backups").glob("memory-*.db"))) == 2
    assert len(list((tmp_path / "backups").glob("quarantine-*.db"))) == 2
    conn.close()


# ---- helpers ---------------------------------------------------------------------------------------


@pytest.fixture
def make_daemon(tmp_path: Path) -> Iterator[Callable[..., DaemonHandle]]:
    started: list[DaemonHandle] = []

    def make(
        *, env: dict[str, str] | None = None, reranker: Any = None, data_dir: Path | None = None, **changes: Any
    ) -> DaemonHandle:
        base = {"SQ_DATA_DIR": str(data_dir or tmp_path), "SQ_VECTOR_DIM": "8", **(env or {})}
        settings = replace(load_settings(base), **changes)
        handle = start_daemon(settings, embedder=FakeEmbedder(dim=8), reranker=reranker or FakeReranker())
        started.append(handle)
        return handle

    yield make
    for handle in started:
        handle.stop()


def db(tmp_path: Path, sql: str, params: Sequence[Any] = ()) -> list[tuple[Any, ...]]:
    conn = sqlite3.connect(f"file:{tmp_path / 'memory.db'}?mode=ro", uri=True)
    try:
        return conn.execute(sql, params).fetchall()
    finally:
        conn.close()


def exchange(path: Path, payload: bytes, replies: int = 1) -> list[dict[str, Any]]:
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
        sock.settimeout(2.0)
        sock.connect(str(path))
        sock.sendall(payload)
        with sock.makefile("rb") as reader:
            return [json.loads(reader.readline()) for _ in range(replies)]


def case_args(task: str = "t", **changes: Any) -> dict[str, Any]:
    args = {
        "task": task,
        "language": "en",
        "decomposition": [],
        "success_criterion": None,
        "criterion_set_at": None,
        "verifiability": "none",
        "outcome": "success",
        "verification": "self",
        "raw_capture_ids": [],
        "categories": [],
    }
    return {**args, **changes}


def seed_answer(c: DaemonClient, verification: str = "self", evidence: Sequence[str] = ()) -> dict[str, str]:
    """Question + alias + source + answer about billing authentication."""
    q = c.call(
        "create_question",
        {
            "template": "Which authentication does the billing api require?",
            "params_schema": {},
            "categories": ["api"],
            "volatile": False,
            "why_no_existing": "empty store",
        },
        CTX,
    )
    c.call(
        "map_alias",
        {"phrasing": "billing api login", "question_id": q, "mapped_by": "memory", "confidence": 0.9},
        CTX,
    )
    src = c.call("create_source", {"kind": "own_execution", "location": "run 1", "trust": "high"}, CTX)
    answer = c.call(
        "record_answer",
        {
            "question_id": q,
            "context_values": {},
            "content": "The billing api requires an oauth bearer token",
            "verification": verification,
            "source_id": src,
            "valid_from": "2026-01-01T00:00:00+00:00",
        },
        {**CTX, "evidence": [src, *evidence]},
    )
    return {"question": q, "source": src, "answer": answer["id"]}


def capture_two(tmp_path: Path, c: DaemonClient) -> list[str]:
    transcript = tmp_path / "t.jsonl"
    transcript.write_text('{"a": "first line of the transcript"}\n', encoding="utf-8")
    result = c.call(
        "capture",
        {"session_id": "s", "transcript_path": str(transcript), "last_assistant_message": "final words"},
    )
    assert result["skipped"] is False and result["new_bytes"] > 0
    return [r[0] for r in db(tmp_path, "select id from raw_capture order by byte_start, kind")]


# ---- protocol --------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "payload",
    [
        b"not json\n",
        b"[1, 2]\n",
        b'{"op": "health", "args": {}, "extra": 1}\n',
        b'{"op": 1, "args": {}}\n',
        b'{"op": "health", "args": []}\n',
        b'{"op": "health", "args": {}, "ctx": "x"}\n',
        b'{"op": "no_such_op", "args": {}}\n',
        b'{"op": "health", "args": {"x": 1}}\n',
        b'{"op": "hint", "args": {"session_id": "s"}}\n',
        b'{"op": "hint", "args": {"session_id": "s", "prompt": 5}}\n',
        b'{"op": "hint", "args": {"session_id": "s", "prompt": "p", "other": 1}}\n',
        b'{"op": "search", "args": {"question": "q", "context": {}, "limit": 0}}\n',
        b'{"op": "search", "args": {"question": "q", "context": {}, "limit": true}}\n',
        b'{"op": "create_source", "args": {"kind": "k", "location": "l", "trust": "high"}}\n',
        b'{"op": "create_source", "args": {"kind": "k", "location": "l", "trust": "high"}, "ctx": {"zzz": 1}}\n',
        b"[" * 100_000 + b"\n",
    ],
)
def test_malformed_requests_are_invalid(daemon: DaemonHandle, payload: bytes) -> None:
    [response] = exchange(daemon.socket_path, payload)
    assert response["ok"] is False
    assert response["error"]["code"] == "invalid"


def test_oversized_request_is_invalid_and_closes_the_connection(daemon: DaemonHandle) -> None:
    line = b'{"op": "health", "args": {"x": "' + b"a" * (1 << 20) + b'"}}\n'
    [response] = exchange(daemon.socket_path, line)
    assert response["error"]["code"] == "invalid"
    assert client(daemon).call("health", {})["status"] == "ok"  # the daemon itself is unharmed


def test_request_of_exactly_the_limit_is_processed(daemon: DaemonHandle) -> None:
    head, tail = b'{"op": "lookup_terms", "args": {"text": "', b'"}}'
    line = head + b"a" * ((1 << 20) - len(head) - len(tail)) + tail
    assert len(line) == 1 << 20
    [response] = exchange(daemon.socket_path, line + b"\n")
    assert response["ok"] is True


def test_several_requests_on_one_connection(daemon: DaemonHandle) -> None:
    payload = b'{"op": "health", "args": {}}\n{"op": "nope", "args": {}}\n{"op": "health", "args": {}, "ctx": null}\n'
    first, second, third = exchange(daemon.socket_path, payload, replies=3)
    assert first["ok"] and third["ok"] and second["error"]["code"] == "invalid"


def test_missing_args_default_to_empty(daemon: DaemonHandle) -> None:
    [response] = exchange(daemon.socket_path, b'{"op": "health"}\n')
    assert response["result"]["run_kind"] == "real"


def test_request_cut_off_without_newline_gets_no_answer(daemon: DaemonHandle) -> None:
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
        sock.settimeout(2.0)
        sock.connect(str(daemon.socket_path))
        sock.sendall(b'{"op": "health"')
        sock.shutdown(socket.SHUT_WR)
        assert sock.recv(10) == b""


def test_internal_error_reports_only_the_exception_class(make_daemon: Callable[..., DaemonHandle]) -> None:
    class Broken:
        def score(self, query: str, docs: Sequence[str]) -> list[float]:
            raise RuntimeError("secret memory content")

    h = make_daemon(reranker=Broken())
    c = client(h)
    seed_answer(c)
    with pytest.raises(DaemonError) as e:
        c.call("search", {"question": "billing api login", "context": {}, "limit": 3})
    assert (e.value.code, e.value.message) == ("internal", "RuntimeError")
    assert c.call("health", {})["status"] == "ok"  # worker survives


def test_idle_connections_are_closed(make_daemon: Callable[..., DaemonHandle], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(server_module._Handler, "timeout", 0.2)
    h = make_daemon()
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
        sock.settimeout(2.0)
        sock.connect(str(h.socket_path))
        assert sock.recv(10) == b""


def test_handler_edge_cases_without_a_socket() -> None:
    class Gone:
        def write(self, data: bytes) -> None:
            raise BrokenPipeError

    class Refusing:
        def track(self, connection: object) -> bool:
            return False

    handler = object.__new__(server_module._Handler)
    handler.wfile = Gone()  # type: ignore[assignment]
    assert handler._send({"ok": True}) is False
    handler.server = Refusing()  # type: ignore[assignment]
    handler.request = object()
    handler.handle()  # returns at once during shutdown


# ---- client ----------------------------------------------------------------------------------------


def stub_server(tmp_path: Path, reply: bytes | None) -> tuple[Path, Callable[[], None]]:
    path = tmp_path / "stub.sock"
    listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    listener.bind(str(path))
    listener.listen(1)
    done = threading.Event()

    def serve_once() -> None:
        listener.settimeout(0.1)
        while not done.is_set():
            try:
                connection, _ = listener.accept()
            except TimeoutError:
                continue
            with connection:
                connection.settimeout(1.0)
                connection.recv(4096)
                if reply is not None:
                    connection.sendall(reply)
                else:
                    done.wait(1.0)  # never answers

    thread = threading.Thread(target=serve_once)
    thread.start()

    def close() -> None:
        done.set()
        thread.join()
        listener.close()

    return path, close


def test_client_timeout_is_unavailable(tmp_path: Path) -> None:
    path, close = stub_server(tmp_path, None)
    try:
        with pytest.raises(DaemonUnavailable):
            DaemonClient(path, timeout_s=0.2).call("health", {})
    finally:
        close()


def test_client_connection_closed_without_answer_is_unavailable(tmp_path: Path) -> None:
    path, close = stub_server(tmp_path, b"")
    try:
        with pytest.raises(DaemonUnavailable):
            DaemonClient(path, timeout_s=1.0).call("health", {})
    finally:
        close()


@pytest.mark.parametrize("reply", [b"garbage\n", b'{"ok": false}\n', b"[]\n"])
def test_client_malformed_response_is_internal_error(tmp_path: Path, reply: bytes) -> None:
    path, close = stub_server(tmp_path, reply)
    try:
        with pytest.raises(DaemonError) as e:
            DaemonClient(path, timeout_s=1.0).call("health", {})
        assert e.value.code == "internal"
    finally:
        close()


def test_client_refused_connection_is_unavailable(tmp_path: Path) -> None:
    path = tmp_path / "dead.sock"
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    sock.bind(str(path))
    sock.close()  # leaves the socket file without a listener
    with pytest.raises(DaemonUnavailable):
        DaemonClient(path, timeout_s=0.5).call("health", {})


# ---- start and stop --------------------------------------------------------------------------------


def test_data_dir_is_created_private(tmp_path: Path, make_daemon: Callable[..., DaemonHandle]) -> None:
    data_dir = tmp_path / "new" / "data"
    make_daemon(data_dir=data_dir)
    assert stat.S_IMODE(os.stat(data_dir).st_mode) == 0o700


def test_second_daemon_on_the_same_socket_is_refused(
    daemon: DaemonHandle, tmp_path: Path, make_daemon: Callable[..., DaemonHandle]
) -> None:
    with pytest.raises(DaemonAlreadyRunning):
        make_daemon()
    assert client(daemon).call("health", {})["status"] == "ok"  # the first one keeps its socket


def test_stale_socket_file_is_replaced(tmp_path: Path, make_daemon: Callable[..., DaemonHandle]) -> None:
    stale = tmp_path / "daemon.sock"
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    sock.bind(str(stale))
    sock.close()
    assert client(make_daemon()).call("health", {})["status"] == "ok"


def test_non_socket_file_at_the_socket_path_is_not_deleted(
    tmp_path: Path, make_daemon: Callable[..., DaemonHandle]
) -> None:
    (tmp_path / "daemon.sock").write_text("precious")
    with pytest.raises(DaemonAlreadyRunning):
        make_daemon()
    assert (tmp_path / "daemon.sock").read_text() == "precious"


def test_busy_listener_counts_as_running(
    tmp_path: Path, make_daemon: Callable[..., DaemonHandle], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(server_module, "_PROBE_TIMEOUT_S", 0.1)
    listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    listener.bind(str(tmp_path / "daemon.sock"))
    listener.listen(0)
    fillers: list[socket.socket] = []
    try:
        for _ in range(8):  # fill the accept queue so that the next connect blocks
            filler = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            filler.settimeout(0.1)
            fillers.append(filler)
            try:
                filler.connect(str(tmp_path / "daemon.sock"))
            except OSError:
                break
        with pytest.raises(DaemonAlreadyRunning, match="cannot probe"):
            make_daemon()
    finally:
        for filler in fillers:
            filler.close()
        listener.close()


def test_vector_dimension_mismatch_is_refused(tmp_path: Path) -> None:
    settings = load_settings({"SQ_DATA_DIR": str(tmp_path), "SQ_VECTOR_DIM": "8"})
    with pytest.raises(ValueError, match="dim"):
        start_daemon(settings, embedder=FakeEmbedder(dim=4), reranker=FakeReranker())
    assert not (tmp_path / "daemon.sock").exists()


def test_failed_start_releases_the_worker(tmp_path: Path) -> None:
    settings = replace(
        load_settings({"SQ_DATA_DIR": str(tmp_path), "SQ_VECTOR_DIM": "8"}), socket_path=tmp_path / ("s" * 150)
    )
    before = threading.active_count()
    with pytest.raises(OSError, match="path"):
        start_daemon(settings, embedder=FakeEmbedder(dim=8), reranker=FakeReranker())
    assert threading.active_count() == before


def test_stop_removes_socket_is_idempotent_and_leaves_no_threads(tmp_path: Path) -> None:
    before = threading.active_count()
    settings = load_settings({"SQ_DATA_DIR": str(tmp_path), "SQ_VECTOR_DIM": "8"})
    h = start_daemon(settings, embedder=FakeEmbedder(dim=8), reranker=FakeReranker())
    idle = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    idle.connect(str(h.socket_path))  # a connected but silent client must not block the shutdown
    h.stop()
    h.stop()
    idle.close()
    assert not h.socket_path.exists()
    assert threading.active_count() == before
    assert len(list((tmp_path / "backups").glob("memory-*.db"))) == 1  # backup on shutdown


def test_backup_runs_on_a_timer_and_failures_do_not_stop_the_daemon(
    tmp_path: Path, make_daemon: Callable[..., DaemonHandle], monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = threading.Event()

    def failing(*args: Any) -> Path:
        calls.set()
        raise OSError("disk full")

    monkeypatch.setattr(server_module, "BACKUP_INTERVAL_S", 0.05)
    monkeypatch.setattr(server_module, "backup", failing)
    h = make_daemon()
    assert calls.wait(2.0)
    assert client(h).call("health", {})["status"] == "ok"
    h.stop()  # the shutdown backup fails as well, the shutdown still completes
    assert not h.socket_path.exists()


def test_daily_backup_timer_writes_backups(tmp_path: Path, make_daemon: Callable[..., DaemonHandle]) -> None:
    server_module.BACKUP_INTERVAL_S, original = 0.05, server_module.BACKUP_INTERVAL_S
    try:
        make_daemon()
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline and not list((tmp_path / "backups").glob("memory-*.db")):
            time.sleep(0.02)
    finally:
        server_module.BACKUP_INTERVAL_S = original
    assert list((tmp_path / "backups").glob("memory-*.db"))


def test_backup_copy_holds_the_data_and_rejects_keep_zero(tmp_path: Path) -> None:
    conn = open_store(tmp_path / "m.db", tmp_path / "q.db", vector_dim=4)
    conn.execute("insert into source(id, kind, location, trust, retrieved_at) values ('s','k','l','high','x')")
    copy = backup(conn, tmp_path / "backups", keep=1)
    assert stat.S_IMODE(os.stat(copy).st_mode) == 0o600
    check = sqlite3.connect(copy)
    assert check.execute("select id from source").fetchall() == [("s",)]
    check.close()
    with pytest.raises(ValueError, match="keep"):
        backup(conn, tmp_path / "backups", keep=0)
    conn.close()


def test_serve_writes_and_removes_pid_file(tmp_path: Path) -> None:
    settings = load_settings({"SQ_DATA_DIR": str(tmp_path), "SQ_VECTOR_DIM": "8"})
    stop = threading.Event()
    thread = threading.Thread(target=serve, args=(settings, FakeEmbedder(dim=8), FakeReranker(), stop))
    thread.start()
    try:
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline and not (tmp_path / "daemon.pid").exists():
            time.sleep(0.02)
        assert (tmp_path / "daemon.pid").read_text().strip() == str(os.getpid())
        assert stat.S_IMODE(os.stat(tmp_path / "daemon.pid").st_mode) == 0o600
        assert DaemonClient(settings.socket_path, 2.0).call("health", {})["status"] == "ok"
    finally:
        stop.set()
        thread.join()
    assert not (tmp_path / "daemon.pid").exists()
    assert not settings.socket_path.exists()


# ---- run kind --------------------------------------------------------------------------------------


def test_evaluation_daemon_stamps_everything_and_ignores_client_run_kind(
    tmp_path: Path, make_daemon: Callable[..., DaemonHandle]
) -> None:
    h = make_daemon(env={"SQ_RUN_KIND": "evaluation"})
    c = client(h)
    assert c.call("health", {})["run_kind"] == "evaluation"
    ids = seed_answer(c)
    c.call("create_source", {"kind": "k", "location": "l", "trust": "high"}, {**CTX, "run_kind": "real"})
    c.call("search", {"question": "billing api login", "context": {}, "limit": 3})
    c.call("record_case", case_args(), CTX)
    capture_two(tmp_path, c)
    assert ids["answer"]
    assert db(tmp_path, "select distinct run_kind from protocol") == [("evaluation",)]
    assert db(tmp_path, "select distinct run_kind from event") == [("evaluation",)]
    assert db(tmp_path, "select distinct run_kind from task_case") == [("evaluation",)]
    assert db(tmp_path, "select count(*) from protocol where operation = 'raw_capture'")[0][0] == 2


def test_default_daemon_stamps_real(tmp_path: Path, daemon: DaemonHandle) -> None:
    c = client(daemon)
    seed_answer(c)
    c.call("search", {"question": "billing api login", "context": {}, "limit": 3})
    assert db(tmp_path, "select distinct run_kind from protocol") == [("real",)]
    assert db(tmp_path, "select distinct run_kind from event") == [("real",)]


# ---- hint and search -------------------------------------------------------------------------------


def test_hint_returns_text_and_records_shown_items(tmp_path: Path, make_daemon: Callable[..., DaemonHandle]) -> None:
    c = client(make_daemon(hint_threshold=0.0))
    ids = seed_answer(c)
    text = c.call("hint", {"session_id": "s1", "prompt": "which authentication does the billing api require"})["text"]
    assert text is not None and ids["answer"] in text
    rows = db(tmp_path, "select item_id, rank, score, session_id from event where type = 'shown_in_hint'")
    assert [(r[0], r[1], r[3]) for r in rows] == [(ids["answer"], 1, "s1")] and rows[0][2] > 0
    assert db(tmp_path, "select count(*) from event where type = 'hint_silent'")[0][0] == 0
    assert "content" not in text and "oauth" not in text  # the hint names ids, never content


def test_hint_with_only_glossary_shows_no_items(tmp_path: Path, daemon: DaemonHandle) -> None:
    c = client(daemon)
    c.call(
        "propose_term",
        {"source_term": "Anmeldung", "target_term": "login", "definition": "d", "context": "c"},
        CTX,
    )
    text = c.call("hint", {"session_id": "s", "prompt": "Die Anmeldung schlägt fehl"})["text"]
    assert "Glossary: Anmeldung" in text
    assert db(tmp_path, "select count(*) from event where type in ('shown_in_hint', 'hint_silent')")[0][0] == 0


def test_hint_without_a_match_records_hint_silent(tmp_path: Path, daemon: DaemonHandle) -> None:
    c = client(daemon)
    seed_answer(c)
    assert c.call("hint", {"session_id": "s", "prompt": "zzz"})["text"] is None
    assert db(tmp_path, "select reason from event where type = 'hint_silent'") == [("no_match",)]


def test_hint_timeout_is_silent(tmp_path: Path, make_daemon: Callable[..., DaemonHandle]) -> None:
    class Slow(FakeReranker):
        def score(self, query: str, docs: Sequence[str]) -> list[float]:
            time.sleep(0.05)
            return super().score(query, docs)

    c = client(make_daemon(reranker=Slow(), hint_threshold=0.0, hint_timeout_s=0.01))
    seed_answer(c)
    assert c.call("hint", {"session_id": "s", "prompt": "billing api authentication"})["text"] is None
    assert db(tmp_path, "select reason from event where type = 'hint_silent'") == [("timeout",)]
    assert db(tmp_path, "select count(*) from event where type = 'shown_in_hint'")[0][0] == 0


def test_search_records_events_and_hint_followed(tmp_path: Path, make_daemon: Callable[..., DaemonHandle]) -> None:
    c = client(make_daemon(hint_threshold=0.0))
    ids = seed_answer(c)
    assert c.call("hint", {"session_id": "s", "prompt": "which authentication does the billing api require"})["text"]
    items = c.call(
        "search",
        {"question": "billing api login", "context": {}, "limit": 5, "categories": ["api"], "session_id": "s"},
    )["items"]
    by_id = {i["id"]: i for i in items}
    assert set(by_id) == {ids["answer"]}  # a question with a usable answer is represented by the answer
    answer = by_id[ids["answer"]]
    assert answer["kind"] == "answer" and answer["question_id"] == ids["question"]
    assert answer["title"] and "oauth" in answer["text"] and answer["verification"] == "self"
    assert answer["trust"] == "high" and 0.0 <= answer["score"] <= 1.0 and "rerank" in answer["signals"]
    counts = dict(db(tmp_path, "select type, count(*) from event group by type"))
    assert counts["question_asked"] == 1 and counts["returned"] == 1 and counts["scored"] == 1
    assert counts["candidate"] == 1 and counts["hint_followed"] == 1
    assert db(tmp_path, "select question_id from event where type = 'question_asked'") == [(ids["question"],)]
    assert db(tmp_path, "select item_id from event where type = 'hint_followed'") == [(ids["answer"],)]


def test_search_without_session_or_hint_records_no_hint_followed(tmp_path: Path, daemon: DaemonHandle) -> None:
    c = client(daemon)
    seed_answer(c)
    c.call("search", {"question": "billing api login", "context": {}, "limit": 5})
    assert db(tmp_path, "select count(*) from event where type = 'hint_followed'")[0][0] == 0
    assert db(tmp_path, "select session_id from event where type = 'question_asked'") == [(None,)]


def test_search_on_empty_store_asks_without_best_question(tmp_path: Path, daemon: DaemonHandle) -> None:
    assert client(daemon).call("search", {"question": "anything", "context": {}, "limit": 3}) == {"items": []}
    assert db(tmp_path, "select question_id from event where type = 'question_asked'") == [(None,)]


def test_hint_records_only_the_items_that_made_it_into_the_text(
    tmp_path: Path, make_daemon: Callable[..., DaemonHandle]
) -> None:
    c = client(make_daemon(hint_threshold=0.0, hint_max_items=1))
    first = seed_answer(c)
    second = c.call(
        "create_question",
        {
            "template": "Which authentication does the billing api use?",
            "params_schema": {},
            "categories": [],
            "volatile": False,
            "why_no_existing": "w",
        },
        CTX,
    )
    c.call(
        "record_answer",
        {
            "question_id": second,
            "context_values": {},
            "content": "billing api authentication is oauth",
            "verification": "self",
            "source_id": first["source"],
        },
        {**CTX, "evidence": [first["source"]]},
    )
    assert c.call("hint", {"session_id": "s", "prompt": "which authentication does the billing api require"})["text"]
    assert db(tmp_path, "select count(*) from event where type = 'shown_in_hint'")[0][0] == 1


def test_closing_server_refuses_new_connections(tmp_path: Path) -> None:
    from concurrent.futures import ThreadPoolExecutor

    executor = ThreadPoolExecutor(max_workers=1)
    server = server_module._Server(tmp_path / "x.sock", executor, None)  # type: ignore[arg-type]
    try:
        with socket.socket() as connection:
            assert server.track(connection) is True
            server.disconnect_clients()
            assert server.track(connection) is False
    finally:
        server.server_close()
        executor.shutdown()


# ---- get / raw evidence / terms --------------------------------------------------------------------


def test_get_answer_case_question_and_unknown_id(tmp_path: Path, daemon: DaemonHandle) -> None:
    c = client(daemon)
    raw = capture_two(tmp_path, c)
    ids = seed_answer(c, verification="human", evidence=[raw[0]])
    answer = c.call("get", {"id": ids["answer"]})
    assert answer["content"].startswith("The billing api") and answer["verification"] == "human"
    assert answer["source"] == {"kind": "own_execution", "location": "run 1", "trust": "high"}
    assert answer["status"] == "active" and answer["question_id"] == ids["question"]
    assert answer["validity"]["valid_from"] == "2026-01-01T00:00:00Z" and answer["context"] == {}
    assert answer["evidence"] == [ids["source"], raw[0]]
    assert answer["stats"]["confirmed"] == {"human": 1}
    case_id = c.call(
        "record_case",
        case_args(
            "deploy the app",
            decomposition=[{"question_id": ids["question"], "position": 0}],
            success_criterion="app is up",
            criterion_set_at="2026-01-02T00:00:00+00:00",
            verifiability="human",
            verification="human",
            raw_capture_ids=raw,
        ),
        CTX,
    )
    c.call(
        "record_hypothesis",
        {
            "case_id": case_id,
            "statement": "token expired",
            "context_values": {"env": "prod"},
            "outcome": "refuted",
            "suspected_cause": "wrong scope",
            "question_id": ids["question"],
        },
        {**CTX, "evidence": [raw[0]]},
    )
    case = c.call("get", {"id": case_id})
    assert case["task"] == "deploy the app" and case["language"] == "en"
    assert case["criterion"] == {"text": "app is up", "set_at": "2026-01-02T00:00:00Z"}
    assert (case["verifiability"], case["outcome"], case["verification"]) == ("human", "success", "human")
    assert case["decomposition"] == [{"question_id": ids["question"], "parent_question_id": None, "position": 0}]
    assert case["hypotheses"][0]["statement"] == "token expired" and case["hypotheses"][0]["context"] == {"env": "prod"}
    assert sorted(case["raw_capture_ids"]) == sorted(raw) and case["family_id"].startswith("fam")
    assert case["stats"]["used"] == 0
    question = c.call("get", {"id": ids["question"]})
    assert question["template"].startswith("Which authentication") and question["status"] == "active"
    assert question["aliases"] == ["billing api login"] and question["active_answer_ids"] == [ids["answer"]]
    for unknown in ("nope", raw[0]):
        with pytest.raises(DaemonError) as e:
            c.call("get", {"id": unknown})
        assert e.value.code == "invalid"


def test_get_does_not_serve_quarantined_answers(daemon: DaemonHandle) -> None:
    c = client(daemon)
    ids = seed_answer(c)
    low = c.call("create_source", {"kind": "web", "location": "x", "trust": "low"}, CTX)
    result = c.call(
        "record_answer",
        {
            "question_id": ids["question"],
            "context_values": {},
            "content": "unverified claim",
            "verification": "none",
            "source_id": low,
        },
        {**CTX, "evidence": [low]},
    )
    assert result["store"] == "quarantine"
    with pytest.raises(DaemonError) as e:
        c.call("get", {"id": result["id"]})
    assert e.value.code == "invalid"


def test_get_raw_evidence_by_ids_and_by_case_with_cap(tmp_path: Path, daemon: DaemonHandle) -> None:
    c = client(daemon)
    raw = capture_two(tmp_path, c)
    contents = {r[0]: r[1] for r in db(tmp_path, "select id, content from raw_capture")}
    by_ids = c.call("get_raw_evidence", {"capture_ids": [*raw, "missing", raw[0]], "max_chars": 10_000})["excerpts"]
    assert [e["id"] for e in by_ids] == raw
    assert {e["id"]: e["content"] for e in by_ids} == contents and by_ids[0]["language"] in ("de", "en", "und")
    capped = c.call("get_raw_evidence", {"capture_ids": raw, "max_chars": 4})["excerpts"]
    assert len(capped) == 1 and len(capped[0]["content"]) == 4
    case_id = c.call("record_case", case_args(verification="human", raw_capture_ids=raw), CTX)
    by_case = c.call("get_raw_evidence", {"case_id": case_id, "max_chars": 10_000})["excerpts"]
    assert sorted(e["id"] for e in by_case) == sorted(raw)
    both = c.call("get_raw_evidence", {"case_id": case_id, "capture_ids": raw, "max_chars": 10_000})["excerpts"]
    assert len(both) == 2
    total = c.call("get_raw_evidence", {"case_id": case_id, "max_chars": 6})["excerpts"]
    assert sum(len(e["content"]) for e in total) == 6
    with pytest.raises(DaemonError) as e:
        c.call("get_raw_evidence", {"max_chars": 5})
    assert e.value.code == "invalid"


def test_lookup_terms_and_register_session(tmp_path: Path, daemon: DaemonHandle) -> None:
    c = client(daemon)
    c.call("propose_term", {"source_term": "Anmeldung", "target_term": "login", "definition": "d", "context": "c"}, CTX)
    terms = c.call("lookup_terms", {"text": "Die Anmeldung schlägt fehl"})["terms"]
    assert terms == [{"source_term": "Anmeldung", "target_term": "login", "status": "proposed"}]
    assert c.call("register_session", {"session_id": "s1", "cc_version": "2.1", "agent_type": "memory"}) == {}
    assert c.call("register_session", {"session_id": "s1"}) == {}  # insert or ignore
    assert db(tmp_path, "select id, cc_version, agent_type from session") == [("s1", "2.1", "memory")]


def test_capture_through_the_daemon(tmp_path: Path, daemon: DaemonHandle) -> None:
    c = client(daemon)
    transcript = tmp_path / "t.jsonl"
    transcript.write_text('{"a": 1}\n', encoding="utf-8")
    first = c.call("capture", {"session_id": "s", "transcript_path": str(transcript)})
    assert first == {"new_bytes": 9, "skipped": False}
    assert c.call("capture", {"session_id": "s", "transcript_path": str(transcript)})["new_bytes"] == 0
    transcript.write_text("{}\n", encoding="utf-8")  # shorter than the stored offset: fail closed
    assert c.call("capture", {"session_id": "s", "transcript_path": str(transcript)}) == {
        "new_bytes": 0,
        "skipped": True,
    }
    assert db(tmp_path, "select count(*) from event where type = 'capture_skipped'")[0][0] == 1


@pytest.mark.parametrize("path", ["relative.jsonl", "/etc/passwd", "/tmp/x.txt"])
def test_capture_rejects_paths_that_are_not_absolute_jsonl(daemon: DaemonHandle, path: str) -> None:
    with pytest.raises(DaemonError) as e:
        client(daemon).call("capture", {"session_id": "s", "transcript_path": path})
    assert e.value.code == "invalid"


# ---- writes ----------------------------------------------------------------------------------------


def test_similar_cases_share_a_family_and_others_do_not(daemon: DaemonHandle) -> None:
    c = client(daemon)
    first = c.call("record_case", case_args("deploy billing service to production"), CTX)
    second = c.call("record_case", case_args("deploy billing service to production"), CTX)
    other = c.call("record_case", case_args("alpha beta gamma delta epsilon zeta eta theta iota"), CTX)
    families = {i: c.call("get", {"id": i})["family_id"] for i in (first, second, other)}
    assert families[first] == families[second] != families[other]


def test_logic_and_human_answers_record_confirmed(tmp_path: Path, daemon: DaemonHandle) -> None:
    c = client(daemon)
    raw = capture_two(tmp_path, c)
    seed_answer(c, verification="logic", evidence=[raw[0]])
    seed_answer(c, verification="self")
    assert db(tmp_path, "select count(*), min(session_id is null) from event where type = 'confirmed'") == [(1, 1)]


def test_write_validation_errors_are_invalid_and_rejections_are_rejected(daemon: DaemonHandle) -> None:
    c = client(daemon)
    bad_args: list[tuple[str, dict[str, Any]]] = [
        ("map_alias", {"phrasing": "p", "question_id": "q", "mapped_by": "memory", "confidence": "high"}),
        ("record_case", case_args(decomposition=[{"question_id": "q"}])),
        ("record_case", case_args(decomposition=["q"])),
        ("record_case", case_args(criterion_set_at="yesterday")),
        ("record_case", case_args(raw_capture_ids="raw")),
        (
            "create_question",
            {"template": "t", "params_schema": {}, "categories": [], "volatile": 0, "why_no_existing": "w"},
        ),
        (
            "create_question",
            {"template": "t", "params_schema": [], "categories": [], "volatile": False, "why_no_existing": "w"},
        ),
    ]
    for op, args in bad_args:
        with pytest.raises(DaemonError) as e:
            c.call(op, args, CTX)
        assert e.value.code == "invalid", op
    with pytest.raises(DaemonError) as e:
        c.call(
            "map_alias", {"phrasing": "p", "question_id": "q_unknown", "mapped_by": "memory", "confidence": 0.5}, CTX
        )
    assert e.value.code == "rejected"
    with pytest.raises(DaemonError) as e:
        c.call("record_case", case_args(), {**CTX, "actor": "hook"})
    assert e.value.code == "rejected"


def test_record_usage_feedback(tmp_path: Path, daemon: DaemonHandle) -> None:
    c = client(daemon)
    ids = seed_answer(c)
    assert c.call("record_usage_feedback", {"item_id": ids["answer"], "helped": "yes", "verification": "logic"}) == {}
    assert (
        c.call(
            "record_usage_feedback",
            {"item_id": ids["answer"], "helped": "no", "verification": "self", "session_id": "s"},
        )
        == {}
    )
    assert dict(db(tmp_path, "select type, count(*) from event group by type")) == {"feedback": 2, "used": 1}
    stats = c.call("get", {"id": ids["answer"]})["stats"]
    assert stats["helped"] == {"logic": 1} and stats["harmed"] == {"self": 1} and stats["used"] == 1
    for args in (
        {"item_id": ids["answer"], "helped": "maybe", "verification": "logic"},
        {"item_id": ids["answer"], "helped": "yes", "verification": "sure"},
        {"item_id": "nope", "helped": "yes", "verification": "logic"},
    ):
        with pytest.raises(DaemonError) as e:
            c.call("record_usage_feedback", args)
        assert e.value.code == "invalid"


# ---- session stamping and report_due ---------------------------------------------------------------


def report(c: DaemonClient, **fields: Any) -> None:
    c.call("report_tool_call", {"session_id": "s", "tool": "Bash", "phase": "post", "ok": True, **fields})


def test_write_is_stamped_by_tool_use_id(tmp_path: Path, daemon: DaemonHandle) -> None:
    c = client(daemon)
    report(
        c,
        session_id="s9",
        agent_type="memory",
        agent_id="a1",
        tool="mcp__silly_questions__create_source",
        tool_use_id="toolu_1",
        phase="pre",
        ok=None,
    )
    c.call("create_source", {"kind": "k", "location": "l", "trust": "high"}, {**CTX, "tool_use_id": "toolu_1"})
    c.call("create_source", {"kind": "k", "location": "m", "trust": "high"}, {**CTX, "tool_use_id": "toolu_unknown"})
    rows = db(tmp_path, "select session_id, agent_type from protocol order by rowid")
    assert rows == [("s9", "memory"), (None, None)]


def test_write_without_session_uses_the_latest_pre_report_for_that_tool(tmp_path: Path, daemon: DaemonHandle) -> None:
    c = client(daemon)
    report(c, session_id="old", tool="mcp__silly_questions__create_source", phase="pre", ok=None)
    report(c, session_id="new", agent_type="memory", tool="mcp__silly_questions__create_source", phase="pre", ok=None)
    report(c, session_id="other", tool="mcp__silly_questions__create_question", phase="pre", ok=None)
    report(c, session_id="post", tool="mcp__silly_questions__create_source", phase="post")
    c.call("create_source", {"kind": "k", "location": "l", "trust": "high"}, CTX)
    c.call("create_source", {"kind": "k", "location": "m", "trust": "high"}, {**CTX, "session_id": "explicit"})
    rows = db(tmp_path, "select session_id, agent_type from protocol order by rowid")
    assert rows == [("new", "memory"), ("explicit", None)]


@pytest.fixture
def make_ops(tmp_path: Path) -> Iterator[Callable[..., MemoryOperations]]:
    opened: list[sqlite3.Connection] = []

    def make(now: list[float], **changes: Any) -> MemoryOperations:
        settings = replace(load_settings({"SQ_DATA_DIR": str(tmp_path), "SQ_VECTOR_DIM": "8"}), **changes)
        conn = open_store(tmp_path / "m.db", tmp_path / "q.db", vector_dim=8)
        opened.append(conn)
        return MemoryOperations(
            conn,
            settings,
            embedder=FakeEmbedder(dim=8),
            reranker=FakeReranker(),
            clock=lambda: datetime(2026, 1, 1, tzinfo=UTC),
            monotonic=lambda: now[0],
        )

    yield make
    for conn in opened:
        conn.close()


def test_old_pre_reports_are_not_used_for_stamping(make_ops: Callable[..., MemoryOperations]) -> None:
    now = [100.0]
    ops = make_ops(now)
    ops.handle(
        "report_tool_call",
        {"session_id": "s", "tool": "mcp__silly_questions__create_source", "phase": "pre"},
        None,
    )
    now[0] += 10.1
    ops.handle("create_source", {"kind": "k", "location": "l", "trust": "high"}, CTX)
    row = ops._conn.execute("select session_id from protocol").fetchone()
    assert row == (None,)


def test_remembered_sessions_are_bounded(
    make_ops: Callable[..., MemoryOperations], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(operations_module, "MAX_SESSIONS", 2)
    ops = make_ops([0.0])
    for session in ("a", "b", "c"):
        ops.handle("hint", {"session_id": session, "prompt": "x"}, None)
    assert list(ops._last_hint) == ["b", "c"]


def test_unknown_ops_and_missing_context_in_direct_calls(make_ops: Callable[..., MemoryOperations]) -> None:
    ops = make_ops([0.0])
    for op in ("nope", "__class__", "handle"):
        with pytest.raises(InvalidRequest):
            ops.handle(op, {}, None)
    with pytest.raises(InvalidRequest):
        ops.handle("create_source", {"kind": "k", "location": "l", "trust": "high"}, None)
    context = WriteContext("memory", None, None, "o", "j")
    assert context.run_kind == "real"  # a client-side default; the daemon overrides it on every write


def test_report_due_reasons(tmp_path: Path, daemon: DaemonHandle) -> None:
    c = client(daemon)
    assert c.call("report_due", {"session_id": "s"})["due"] is False  # nothing happened yet
    report(c, tool="Bash")
    report(c, session_id="elsewhere", agent_type="memory")
    assert c.call("report_due", {"session_id": "s"})["due"] is False  # other tools and sessions do not count
    report(c, tool="Agent", subagent_type="memory", phase="pre", ok=None)
    first = c.call("report_due", {"session_id": "s"})
    assert first["due"] is True and first["reason"]
    assert db(tmp_path, "select id, reminder_issued_at is not null from session") == [("s", 1)]
    report(c, tool="mcp__silly_questions__get")
    assert c.call("report_due", {"session_id": "s"})["due"] is True  # new memory use after the reminder
    report(c, tool="mcp__silly_questions__record_case")  # the recording itself is no memory use
    assert c.call("report_due", {"session_id": "s"})["due"] is False
    with pytest.raises(DaemonError) as e:
        report(c, phase="during")
    assert e.value.code == "invalid"


def test_report_due_keeps_existing_session_row(tmp_path: Path, daemon: DaemonHandle) -> None:
    c = client(daemon)
    c.call("register_session", {"session_id": "s", "cc_version": "2.1", "agent_type": "main"})
    report(c, tool="mcp__silly_questions__search")
    assert c.call("report_due", {"session_id": "s"})["due"] is True
    assert db(tmp_path, "select cc_version, reminder_issued_at is not null from session") == [("2.1", 1)]
