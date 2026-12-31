import json
import os
import socket
import sqlite3
import stat
import threading
import time
from collections.abc import Callable, Iterator, Sequence
from dataclasses import replace
from datetime import UTC, datetime, timedelta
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
from silly_questions.eval import funnel as funnel_module
from silly_questions.retrieval.fakes import FakeEmbedder, FakeReranker
from silly_questions.store.db import open_store
from silly_questions.store.types import Verification
from silly_questions.write.service import WriteContext, WriteRejected
from tests.helpers import HookedClient, write_answer

CTX = {"actor": "memory", "occasion": "case:c0", "justification": "integration test", "evidence": []}
REPORT_CTX = {"actor": "memory"}
TERM = {"source_term": "PW", "target_term": "password", "definition": "d", "context": "auth"}


@pytest.fixture
def daemon(tmp_path: Path) -> Iterator[DaemonHandle]:
    settings = load_settings({"SQ_DATA_DIR": str(tmp_path), "SQ_VECTOR_DIM": "8"})
    h = start_daemon(settings, embedder=FakeEmbedder(dim=8), reranker=FakeReranker())
    yield h
    h.stop()


def client(h: DaemonHandle) -> DaemonClient:
    """A client whose memory writes carry the hook's pre report (see ``HookedClient``)."""
    return HookedClient(h.socket_path, timeout_s=2.0)


def test_health_and_socket_permissions(daemon: DaemonHandle) -> None:
    assert client(daemon).call("health", {})["status"] == "ok"
    assert stat.S_IMODE(os.stat(daemon.socket_path).st_mode) == 0o600


def test_rejected_write_maps_to_error_code(daemon: DaemonHandle) -> None:
    with pytest.raises(DaemonError) as e:
        client(daemon).call("propose_term", TERM, {**CTX, "justification": ""})
    assert e.value.code == "rejected"


def test_parallel_writes_are_serialised(daemon: DaemonHandle) -> None:
    errors: list[Exception] = []

    def write(i: int) -> None:
        try:
            client(daemon).call("propose_term", {**TERM, "source_term": f"t{i}"}, CTX)
        except Exception as exc:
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
            "agent_type": "reasoner",
            "tool": "Agent",
            "subagent_type": "memory",
            "phase": "pre",
        },
    )
    assert c.call("report_due", {"session_id": "s"})["due"] is True
    assert c.call("report_due", {"session_id": "s"})["due"] is False  # reminder already issued
    record_case(c, session_id="s")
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
        *,
        env: dict[str, str] | None = None,
        embedder: Any = None,
        reranker: Any = None,
        data_dir: Path | None = None,
        **changes: Any,
    ) -> DaemonHandle:
        base = {"SQ_DATA_DIR": str(data_dir or tmp_path), "SQ_VECTOR_DIM": "8", **(env or {})}
        settings = replace(load_settings(base), **changes)
        handle = start_daemon(settings, embedder=embedder or FakeEmbedder(dim=8), reranker=reranker or FakeReranker())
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


STEP = {"step": 1, "question": "new:q1", "asked": "What was asked?", "user_input": "Mach das"}
QUESTION = {
    "ref": "new:q1",
    "template": "What was asked?",
    "params_schema": {},
    "categories": [],
    "volatile": False,
    "why_no_existing": "empty store",
    "justification": "asked",
}


def case_args(task: str = "t", **changes: Any) -> dict[str, Any]:
    args = {
        "task": task,
        "language": "en",
        "questions": [STEP],
        "success_criterion": None,
        "criterion_set_at": None,
        "verifiability": "none",
        "outcome": "success",
        "verification": "self",
        "raw_capture_ids": [],
        "categories": [],
        "justification": "integration test",
    }
    return {**args, **changes}


def record_case(c: DaemonClient, task: str = "t", *, session_id: str = "hooked", **changes: Any) -> dict[str, Any]:
    """A report with only a case; returns the result."""
    ctx = {**REPORT_CTX, "session_id": session_id}
    result: dict[str, Any] = c.call("record_report", {"case": case_args(task, **changes), "questions": [QUESTION]}, ctx)
    return result


def seed_answer(
    c: DaemonClient, tmp_path: Path, verification: Verification = "self", evidence: Sequence[str] = ()
) -> dict[str, str]:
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
    content = "The billing api requires an oauth bearer token"
    source, answer = write_answer(tmp_path, q, content, verification=verification, evidence=evidence)
    return {"question": q, "source": source, "answer": answer.id}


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
        json.dumps({"op": "propose_term", "args": TERM}).encode() + b"\n",  # no ctx
        json.dumps({"op": "propose_term", "args": TERM, "ctx": {"zzz": 1}}).encode() + b"\n",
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


def test_internal_error_reports_only_the_exception_class(
    tmp_path: Path, make_daemon: Callable[..., DaemonHandle]
) -> None:
    class Broken:
        def score(self, query: str, docs: Sequence[str]) -> list[float]:
            raise RuntimeError("secret memory content")

    h = make_daemon(reranker=Broken())
    c = client(h)
    seed_answer(c, tmp_path)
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
    c.call("record_report", report_args(), REPORT_CTX)
    c.call("propose_term", TERM, {**CTX, "run_kind": "real"})
    c.call("search", {"question": "billing api login", "context": {}, "limit": 3})
    capture_two(tmp_path, c)
    assert db(tmp_path, "select distinct run_kind from protocol") == [("evaluation",)]
    assert db(tmp_path, "select distinct run_kind from event") == [("evaluation",)]
    assert db(tmp_path, "select distinct run_kind from task_case") == [("evaluation",)]
    assert db(tmp_path, "select count(*) from protocol where operation = 'raw_capture'")[0][0] == 2


def test_default_daemon_stamps_real(tmp_path: Path, daemon: DaemonHandle) -> None:
    c = client(daemon)
    seed_answer(c, tmp_path)
    c.call("search", {"question": "billing api login", "context": {}, "limit": 3})
    assert db(tmp_path, "select distinct run_kind from protocol") == [("real",)]
    assert db(tmp_path, "select distinct run_kind from event") == [("real",)]


# ---- hint and search -------------------------------------------------------------------------------


def test_hint_returns_text_and_records_shown_items(tmp_path: Path, make_daemon: Callable[..., DaemonHandle]) -> None:
    c = client(make_daemon(hint_threshold=0.0))
    ids = seed_answer(c, tmp_path)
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
    seed_answer(c, tmp_path)
    assert c.call("hint", {"session_id": "s", "prompt": "zzz"})["text"] is None
    assert db(tmp_path, "select reason from event where type = 'hint_silent'") == [("no_match",)]


def test_hint_timeout_is_silent(tmp_path: Path, make_daemon: Callable[..., DaemonHandle]) -> None:
    class Slow(FakeReranker):
        def score(self, query: str, docs: Sequence[str]) -> list[float]:
            time.sleep(0.05)
            return super().score(query, docs)

    c = client(make_daemon(reranker=Slow(), hint_threshold=0.0, hint_timeout_s=0.01))
    seed_answer(c, tmp_path)
    assert c.call("hint", {"session_id": "s", "prompt": "billing api authentication"})["text"] is None
    assert db(tmp_path, "select reason from event where type = 'hint_silent'") == [("timeout",)]
    assert db(tmp_path, "select count(*) from event where type = 'shown_in_hint'")[0][0] == 0


def test_search_records_events_and_hint_followed(tmp_path: Path, make_daemon: Callable[..., DaemonHandle]) -> None:
    c = client(make_daemon(hint_threshold=0.0))
    ids = seed_answer(c, tmp_path)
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
    assert answer["trust"] == "high" and not {"score", "signals"} & answer.keys()
    counts = dict(db(tmp_path, "select type, count(*) from event group by type"))
    assert counts["question_asked"] == 1 and counts["returned"] == 1 and counts["scored"] == 1
    assert counts["candidate"] == 1 and counts["hint_followed"] == 1
    assert db(tmp_path, "select question_id from event where type = 'question_asked'") == [(ids["question"],)]
    assert db(tmp_path, "select item_id from event where type = 'hint_followed'") == [(ids["answer"],)]


def test_search_returns_excerpts_and_get_the_full_entry(tmp_path: Path, daemon: DaemonHandle) -> None:
    c = client(daemon)
    ids = seed_answer(c, tmp_path)
    content = "billing login " + "word " * 100
    _, written = write_answer(tmp_path, ids["question"], content)
    items = c.call("search", {"question": "billing api login", "context": {}, "limit": 8})["items"]
    [item] = [i for i in items if i["id"] == written.id]
    assert len(item["text"]) <= operations_module.SEARCH_EXCERPT_CHARS and item["text"].endswith("word…")
    assert c.call("get", {"id": written.id})["content"] == content


def test_search_without_session_or_hint_records_no_hint_followed(tmp_path: Path, daemon: DaemonHandle) -> None:
    c = client(daemon)
    seed_answer(c, tmp_path)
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
    seed_answer(c, tmp_path)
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
    write_answer(tmp_path, second, "billing api authentication is oauth")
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
    ids = seed_answer(c, tmp_path, verification="human", evidence=[raw[0]])
    answer = c.call("get", {"id": ids["answer"]})
    assert answer["content"].startswith("The billing api") and answer["verification"] == "human"
    assert answer["source"] == {"kind": "own_execution", "location": "run 1", "trust": "high"}
    assert answer["status"] == "active" and answer["question_id"] == ids["question"]
    assert answer["validity"]["valid_from"] == "2026-01-01T00:00:00Z" and answer["context"] == {}
    assert answer["evidence"] == [ids["source"], raw[0]]
    case = case_args(
        "deploy the app",
        questions=[
            {**STEP, "question": ids["question"], "user_input": "Bitte deployen", "known_items": [ids["answer"]]}
        ],
        success_criterion="app is up",
        criterion_set_at="2026-01-02T00:00:00+00:00",
        verifiability="human",
        verification="human",
        raw_capture_ids=raw,
    )
    hypothesis = {
        "statement": "token expired",
        "context_values": {"env": "prod"},
        "outcome": "refuted",
        "suspected_cause": "wrong scope",
        "step": 1,
        "raw_capture_ids": [raw[0]],
        "justification": "tested",
    }
    case_id = c.call("record_report", {"case": case, "hypotheses": [hypothesis]}, REPORT_CTX)["case"]
    case = c.call("get", {"id": case_id})
    assert case["task"] == "deploy the app" and case["language"] == "en"
    assert case["criterion"] == {"text": "app is up", "set_at": "2026-01-02T00:00:00Z"}
    assert (case["verifiability"], case["outcome"], case["verification"]) == ("human", "success", "human")
    [step] = case["decomposition"]
    assert step["question_id"] == ids["question"] and step["question"].startswith("Which authentication")
    assert (step["step"], step["user_input"], step["parent_steps"]) == (1, "Bitte deployen", [])
    assert case["hypotheses"][0]["step"] == 1 and "attempts" not in step
    [solution] = step["solutions"]
    assert solution["id"] == ids["answer"] and solution["new"] is False and solution["status"] == "active"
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


def test_get_does_not_serve_quarantined_answers(tmp_path: Path, daemon: DaemonHandle) -> None:
    c = client(daemon)
    ids = seed_answer(c, tmp_path)
    _, answer = write_answer(tmp_path, ids["question"], "unverified claim", verification="none", trust="low")
    assert answer.store == "quarantine"
    with pytest.raises(DaemonError) as e:
        c.call("get", {"id": answer.id})
    assert e.value.code == "invalid"
    assert c.call("get", {"id": ids["question"]})["quarantined_answers"] == 1


def test_a_question_answered_only_in_quarantine_does_not_look_open(daemon: DaemonHandle) -> None:
    c = client(daemon)
    source = {"ref": "new:s1", "kind": "web_page", "location": "l", "trust": "low", "justification": "read"}
    result = c.call("record_report", report_args(sources=[source]), REPORT_CTX)
    items = c.call("search", {"question": "billing api login", "context": {}, "limit": 5})["items"]
    [question] = [item for item in items if item["kind"] == "question"]
    assert question["id"] == result["questions"]["new:q1"] and question["quarantined_answers"] == 1
    assert "oauth" not in json.dumps(items)  # named, but its content stays out
    [step] = c.call("get", {"id": result["case"]})["decomposition"]
    assert [(s["id"], s["status"]) for s in step["solutions"]] == [(result["answers"][0]["id"], "quarantined")]


@pytest.mark.parametrize("steps", ["1", [0], ["1"]])
def test_parent_steps_must_be_a_list_of_step_numbers(daemon: DaemonHandle, steps: Any) -> None:
    with pytest.raises(DaemonError, match="invalid argument: parent_steps"):
        record_case(client(daemon), questions=[{**STEP, "parent_steps": steps}])


def test_get_raw_evidence_by_ids_and_by_case_with_cap(tmp_path: Path, daemon: DaemonHandle) -> None:
    c = client(daemon)
    raw = capture_two(tmp_path, c)
    contents = {r[0]: r[1] for r in db(tmp_path, "select id, content from raw_capture")}
    by_ids = c.call("get_raw_evidence", {"capture_ids": [*raw, "missing", raw[0]], "max_chars": 10_000})["excerpts"]
    assert [e["id"] for e in by_ids] == raw
    transcript, snapshot = by_ids
    assert json.loads(transcript["content"]) == {"unparsed": contents[raw[0]].strip()} and by_ids[0]["language"] in (
        "de",
        "en",
        "und",
    )
    assert json.loads(snapshot["content"]) == {"role": "assistant", "text": contents[raw[1]]}
    capped = c.call("get_raw_evidence", {"capture_ids": raw, "max_chars": 4})["excerpts"]
    assert len(capped) == 1 and len(capped[0]["content"]) == 4
    case_id = record_case(c, verification="human", raw_capture_ids=raw)["case"]
    by_case = c.call("get_raw_evidence", {"case_id": case_id, "max_chars": 10_000})["excerpts"]
    assert sorted(e["id"] for e in by_case) == sorted(raw)
    both = c.call("get_raw_evidence", {"case_id": case_id, "capture_ids": raw, "max_chars": 10_000})["excerpts"]
    assert len(both) == 2
    total = c.call("get_raw_evidence", {"case_id": case_id, "max_chars": 6})["excerpts"]
    assert sum(len(e["content"]) for e in total) == 6
    with pytest.raises(DaemonError) as e:
        c.call("get_raw_evidence", {"max_chars": 5})
    assert e.value.code == "invalid"


def test_get_raw_evidence_reads_on_with_offset_across_captures(tmp_path: Path, daemon: DaemonHandle) -> None:
    c = client(daemon)
    raw = capture_two(tmp_path, c)
    whole = c.call("get_raw_evidence", {"capture_ids": raw, "max_chars": 10_000})
    text = "".join(e["content"] for e in whole["excerpts"])
    assert whole["total_chars"] == len(text) and whole["next_offset"] is None
    pages, offset = [], 0
    while offset is not None:
        page = c.call("get_raw_evidence", {"capture_ids": raw, "max_chars": 7, "offset": offset})
        pages += [e["content"] for e in page["excerpts"]]
        offset = page["next_offset"]
    assert "".join(pages) == text
    exact = c.call("get_raw_evidence", {"capture_ids": raw, "max_chars": len(text)})
    assert exact["next_offset"] is None
    beyond = c.call("get_raw_evidence", {"capture_ids": raw, "max_chars": 7, "offset": len(text)})
    assert beyond == {"excerpts": [], "total_chars": len(text), "next_offset": None}


def test_get_raw_evidence_searches_several_texts_in_one_call(tmp_path: Path, daemon: DaemonHandle) -> None:
    c = client(daemon)
    raw = capture_two(tmp_path, c)
    found = c.call("get_raw_evidence", {"capture_ids": raw, "max_chars": 4000, "contains": ["FINAL", "nowhere"]})
    [final, nowhere] = found["matches"]
    assert nowhere == {"contains": "nowhere", "hits": 0, "excerpts": []}
    [excerpt] = final["excerpts"]
    assert final["hits"] == 1 and excerpt["id"] == raw[1]
    whole = c.call("get_raw_evidence", {"capture_ids": [raw[1]], "max_chars": 4000, "offset": excerpt["offset"]})
    assert whole["excerpts"][0]["content"] == excerpt["content"]


def test_evidence_search_prefers_results_over_claims_and_then_the_newest(tmp_path: Path, daemon: DaemonHandle) -> None:
    c = client(daemon)
    path = tmp_path / "t.jsonl"
    texts = ["needle old", "needle new", *(f"needle claim {i} " + "x" * 300 for i in range(20))]
    entries = [
        {"type": "user" if i < 2 else "assistant", "origin": {"kind": "human"}, "message": {"content": text}}
        for i, text in enumerate(texts)
    ]
    path.write_text("".join(json.dumps(e) + "\n" for e in entries))
    c.call("capture", {"session_id": "s", "transcript_path": str(path)})
    raw = [r[0] for r in db(tmp_path, "select id from raw_capture")]

    def shown(max_chars: int) -> list[str]:
        args = {"capture_ids": raw, "max_chars": max_chars, "contains": ["needle"]}
        [match] = c.call("get_raw_evidence", args)["matches"]
        assert match["hits"] == 22
        return [e["content"] for e in match["excerpts"]]

    assert [json.loads(content)["text"] for content in shown(100)] == ["needle new"]
    old, new, claim = shown(600)
    assert "needle old" in old and "needle new" in new and "needle claim 19" in claim
    assert shown(20) == [new]  # the best hit is shown in full even if it exceeds the budget


def test_every_searched_text_gets_the_same_share(tmp_path: Path, daemon: DaemonHandle) -> None:
    c = client(daemon)
    path = tmp_path / "t.jsonl"
    path.write_text("".join(json.dumps({"type": "assistant", "message": {"content": "a b"}}) + "\n" for _ in range(50)))
    c.call("capture", {"session_id": "s", "transcript_path": str(path)})
    raw = [r[0] for r in db(tmp_path, "select id from raw_capture")]
    size = len('{"role":"assistant","text":"a b"}\n')
    args = {"capture_ids": raw, "max_chars": 10 * size, "contains": ["a", "b"]}
    assert [len(m["excerpts"]) for m in c.call("get_raw_evidence", args)["matches"]] == [5, 5]


def test_the_captures_of_a_case_are_searched_from_old_to_new(tmp_path: Path, daemon: DaemonHandle) -> None:
    c = client(daemon)
    path = tmp_path / "t.jsonl"
    path.touch()
    for i in range(6):
        write_lines(path, f"needle {i}", append=True)
        c.call("capture", {"session_id": "s", "transcript_path": str(path)})
    raw = [r[0] for r in db(tmp_path, "select id from raw_capture order by rowid")]
    case_id = record_case(c, raw_capture_ids=sorted(raw))["case"]
    args = {"case_id": case_id, "max_chars": 4000, "contains": ["needle"]}
    [match] = c.call("get_raw_evidence", args)["matches"]
    assert len(raw) == 6 and [e["id"] for e in match["excerpts"]] == raw


def test_get_raw_evidence_is_capped_per_call(tmp_path: Path, daemon: DaemonHandle) -> None:
    c = client(daemon)
    cap = operations_module.MAX_EVIDENCE_CHARS
    transcript = tmp_path / "t.jsonl"
    write_lines(transcript, "x" * (cap + 1))
    c.call("capture", {"session_id": "s", "transcript_path": str(transcript)})
    raw = [r[0] for r in db(tmp_path, "select id from raw_capture")]
    page = c.call("get_raw_evidence", {"capture_ids": raw, "max_chars": 10 * cap})
    assert len(page["excerpts"][0]["content"]) == cap and page["next_offset"] == cap


@pytest.mark.parametrize(
    "bad",
    [
        {"max_chars": 0},
        {"offset": -1},
        {"contains": "text"},
        {"contains": []},
        {"contains": [" "]},
        {"contains": ["x"] * 7},
        {"contains": ["x"], "offset": 0},
    ],
)
def test_get_raw_evidence_rejects_bad_arguments(daemon: DaemonHandle, bad: dict[str, Any]) -> None:
    with pytest.raises(DaemonError) as e:
        client(daemon).call("get_raw_evidence", {"capture_ids": ["x"], "max_chars": 5, **bad})
    assert e.value.code == "invalid"


def test_embed_gives_a_vector_for_every_text_and_stores_nothing(tmp_path: Path, daemon: DaemonHandle) -> None:
    c = DaemonClient(daemon.socket_path, 5)
    answer = c.call("embed", {"texts": ["does it rain", "does it snow"]})
    assert answer == {"model": "BAAI/bge-m3", "vectors": FakeEmbedder(dim=8).embed(["does it rain", "does it snow"])}
    assert c.call("embed", {"texts": []})["vectors"] == []
    for texts in (["x"] * 65, ["x" * 2001]):
        with pytest.raises(DaemonError, match="at most 64 texts with 2000 characters"):
            c.call("embed", {"texts": texts})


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


# ---- session evidence ------------------------------------------------------------------------------


def write_lines(path: Path, *texts: str, append: bool = False) -> None:
    with path.open("a" if append else "w", encoding="utf-8") as handle:
        for text in texts:
            handle.write(json.dumps({"text": text}) + "\n")


def test_register_session_stores_a_valid_transcript_path(tmp_path: Path, daemon: DaemonHandle) -> None:
    c = client(daemon)
    c.call("register_session", {"session_id": "s1", "transcript_path": str(tmp_path / "t.jsonl")})
    c.call("register_session", {"session_id": "s2", "transcript_path": "relative.jsonl"})
    c.call("register_session", {"session_id": "s3", "transcript_path": "/tmp/x.txt"})
    c.call("register_session", {"session_id": "s4"})
    rows = dict(db(tmp_path, "select id, transcript_path from session"))
    assert rows == {"s1": str(tmp_path / "t.jsonl"), "s2": None, "s3": None, "s4": None}


def test_capture_stores_the_transcript_path_and_keeps_a_registered_session(
    tmp_path: Path, daemon: DaemonHandle
) -> None:
    c = client(daemon)
    transcript = tmp_path / "t.jsonl"
    write_lines(transcript, "one")
    c.call("register_session", {"session_id": "s", "cc_version": "2.1.1", "agent_type": "reasoner"})
    c.call("capture", {"session_id": "s", "transcript_path": str(transcript)})
    c.call("capture", {"session_id": "new", "transcript_path": str(transcript)})
    rows = db(tmp_path, "select id, cc_version, transcript_path from session order by id")
    assert rows == [("new", None, str(transcript)), ("s", "2.1.1", str(transcript))]


def test_session_evidence_captures_up_to_now_and_lists_transcript_captures(
    tmp_path: Path, daemon: DaemonHandle
) -> None:
    c = client(daemon)
    transcript = tmp_path / "t.jsonl"
    write_lines(transcript, "first line")
    c.call("register_session", {"session_id": "s", "transcript_path": str(transcript)})
    first = c.call("session_evidence", {"session_id": "s"})
    assert first["session_id"] == "s" and len(first["capture_ids"]) == 1 and first["chars"] > 0
    write_lines(transcript, "second line", append=True)
    second = c.call("session_evidence", {"session_id": "s"})
    assert len(second["capture_ids"]) == 2 and second["capture_ids"][0] == first["capture_ids"][0]
    contents = [r[0] for r in db(tmp_path, "select content from raw_capture order by byte_start")]
    evidence = c.call("get_raw_evidence", {"capture_ids": second["capture_ids"], "max_chars": 10_000})
    assert second["chars"] == evidence["total_chars"] and "second line" in contents[1]
    assert c.call("session_evidence", {"session_id": "s"}) == second  # nothing new: same answer
    assert db(tmp_path, "select count(*) from raw_capture where kind = 'stop_snapshot'")[0][0] == 0


def test_session_evidence_ignores_stop_snapshots(tmp_path: Path, daemon: DaemonHandle) -> None:
    c = client(daemon)
    transcript = tmp_path / "t.jsonl"
    write_lines(transcript, "line")
    c.call("capture", {"session_id": "s", "transcript_path": str(transcript), "last_assistant_message": "words"})
    evidence = c.call("session_evidence", {"session_id": "s"})
    assert len(evidence["capture_ids"]) == 1
    assert db(tmp_path, "select count(*) from raw_capture")[0][0] == 2


def test_session_evidence_joins_the_session_through_the_pre_report(tmp_path: Path, daemon: DaemonHandle) -> None:
    c = client(daemon)
    transcript = tmp_path / "t.jsonl"
    write_lines(transcript, "line")
    c.call("register_session", {"session_id": "reported", "transcript_path": str(transcript)})
    c.call(
        "report_tool_call",
        {"session_id": "reported", "tool": "mcp__silly_questions__get_session_evidence", "phase": "pre"}
        | {"tool_use_id": "toolu_9"},
    )
    result = c.call("session_evidence", {"session_id": "stale"}, {"tool_use_id": "toolu_9"})
    assert result["session_id"] == "reported" and len(result["capture_ids"]) == 1


@pytest.mark.parametrize(
    ("args", "ctx"),
    [
        ({"session_id": "unknown"}, None),
        ({}, None),
        ({}, {"tool_use_id": "nothing"}),
        ({"session_id": "s"}, {"actor": "memory"}),
        ({"session_id": 1}, None),
        ({"session_id": "s"}, {"tool_use_id": 1}),
    ],
)
def test_session_evidence_needs_a_known_session(
    tmp_path: Path, daemon: DaemonHandle, args: dict[str, Any], ctx: dict[str, Any] | None
) -> None:
    c = client(daemon)
    transcript = tmp_path / "t.jsonl"
    write_lines(transcript, "line")
    c.call("register_session", {"session_id": "s", "transcript_path": str(transcript)})
    with pytest.raises(DaemonError) as e:
        c.call("session_evidence", args, ctx)
    assert e.value.code == "invalid"


def test_session_evidence_needs_a_stored_transcript_path(daemon: DaemonHandle) -> None:
    c = client(daemon)
    c.call("register_session", {"session_id": "s"})
    with pytest.raises(DaemonError) as e:
        c.call("session_evidence", {"session_id": "s"})
    assert e.value.code == "invalid"


# ---- writes ----------------------------------------------------------------------------------------


def test_similar_cases_share_a_family_and_others_do_not(daemon: DaemonHandle) -> None:
    c = client(daemon)
    first = record_case(c, "deploy billing service to production")["case"]
    second = record_case(c, "deploy billing service to production")["case"]
    other = record_case(c, "alpha beta gamma delta epsilon zeta eta theta iota")["case"]
    families = {i: c.call("get", {"id": i})["family_id"] for i in (first, second, other)}
    assert families[first] == families[second] != families[other]


def test_a_follow_up_case_names_the_case_it_continues(daemon: DaemonHandle) -> None:
    c = client(daemon)
    first = record_case(c, "deploy billing service to production")["case"]
    second = record_case(c, "roll back the billing deployment", follows=first)["case"]
    assert c.call("get", {"id": second})["follows"] == first
    assert c.call("get", {"id": first})["follows"] is None
    with pytest.raises(DaemonError) as unknown:
        record_case(c, follows="case_ghost")
    assert unknown.value.code == "rejected"
    with pytest.raises(DaemonError) as not_text:
        record_case(c, follows=[first])
    assert not_text.value.code == "invalid"


def test_write_validation_errors_are_invalid_and_rejections_are_rejected(daemon: DaemonHandle) -> None:
    c = client(daemon)
    bad_args: list[tuple[str, dict[str, Any]]] = [
        ("map_alias", {"phrasing": "p", "question_id": "q", "mapped_by": "memory", "confidence": "high"}),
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
        c.call("propose_term", TERM, {**CTX, "actor": "hook"})
    assert e.value.code == "rejected"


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
        tool="mcp__silly_questions__propose_term",
        tool_use_id="toolu_1",
        phase="pre",
        ok=None,
    )
    c.call("propose_term", TERM, {**CTX, "tool_use_id": "toolu_1"})
    rows = db(tmp_path, "select session_id, agent_type from protocol order by rowid")
    assert rows == [("s9", "memory")]


@pytest.fixture
def make_ops(tmp_path: Path) -> Iterator[Callable[..., MemoryOperations]]:
    opened: list[sqlite3.Connection] = []

    def make(now: list[float], **changes: Any) -> MemoryOperations:
        settings = replace(load_settings({"SQ_DATA_DIR": str(tmp_path), "SQ_VECTOR_DIM": "8"}), **changes)
        conn = open_store(settings.main_db, settings.quarantine_db, vector_dim=8)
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


def test_context_without_tool_use_id_and_session_uses_the_latest_pre_report_for_that_tool(
    make_ops: Callable[..., MemoryOperations],
) -> None:
    # Stamping only: such a write is not authorized (no tool_use_id), see the write authorization tests.
    ops = make_ops([100.0])
    for fields in (
        {"session_id": "old", "tool": "mcp__silly_questions__propose_term", "phase": "pre"},
        {"session_id": "new", "agent_type": "memory", "tool": "mcp__silly_questions__propose_term", "phase": "pre"},
        {"session_id": "other", "tool": "mcp__silly_questions__create_question", "phase": "pre"},
        {"session_id": "post", "tool": "mcp__silly_questions__propose_term", "phase": "post"},
    ):
        ops.handle("report_tool_call", fields, None)
    context = ops._context("propose_term", CTX)
    assert (context.session_id, context.agent_type) == ("new", "memory")
    assert ops._context("propose_term", {**CTX, "session_id": "explicit"}).session_id == "explicit"
    with pytest.raises(WriteRejected, match="no tool_use_id"):
        ops.handle("propose_term", TERM, CTX)


def test_old_pre_reports_are_not_used_for_stamping(make_ops: Callable[..., MemoryOperations]) -> None:
    now = [100.0]
    ops = make_ops(now)
    ops.handle(
        "report_tool_call",
        {"session_id": "s", "tool": "mcp__silly_questions__propose_term", "phase": "pre"},
        None,
    )
    now[0] += 10.1
    assert ops._context("propose_term", CTX).session_id is None


def test_a_direct_call_does_not_wait_for_the_report(make_ops: Callable[..., MemoryOperations]) -> None:
    ops = make_ops([0.0])
    with pytest.raises(operations_module.AwaitingReport):  # the server retries it, the worker never waits
        ops.handle("propose_term", TERM, {**CTX, "tool_use_id": "toolu_none"})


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
        ops.handle("propose_term", TERM, None)
    context = WriteContext("memory", None, None, "o", "j")
    assert context.run_kind == "real"  # a client-side default; the daemon overrides it on every write


def test_report_due_reasons(tmp_path: Path, daemon: DaemonHandle) -> None:
    c = client(daemon)
    assert c.call("report_due", {"session_id": "s"})["due"] is False  # nothing happened yet
    report(c, tool="Bash")
    report(c, session_id="elsewhere", tool="Agent", subagent_type="memory", phase="pre", ok=None)
    assert c.call("report_due", {"session_id": "s"})["due"] is False  # other tools and sessions do not count
    report(c, tool="Agent", subagent_type="memory", phase="pre", ok=None)
    first = c.call("report_due", {"session_id": "s"})
    assert first["due"] is True and first["reason"]
    assert db(tmp_path, "select id, reminder_issued_at is not null from session") == [("s", 1)]
    report(c, tool="Agent", subagent_type="memory", phase="post")  # the end of the consultation is no new use
    assert c.call("report_due", {"session_id": "s"})["due"] is False
    report(c, tool="mcp__silly_questions__get", agent_type="memory", phase="pre", ok=None)
    assert c.call("report_due", {"session_id": "s"})["due"] is False  # the subagent's own calls are no consultation
    report(c, tool="Agent", subagent_type="memory", phase="pre", ok=None)
    assert c.call("report_due", {"session_id": "s"})["due"] is True  # a new consultation after the reminder
    with pytest.raises(DaemonError) as e:
        report(c, phase="during")
    assert e.value.code == "invalid"


def test_report_due_keeps_existing_session_row(tmp_path: Path, daemon: DaemonHandle) -> None:
    c = client(daemon)
    c.call("register_session", {"session_id": "s", "cc_version": "2.1", "agent_type": "main"})
    report(c, tool="Agent", subagent_type="memory", phase="pre", ok=None)
    assert c.call("report_due", {"session_id": "s"})["due"] is True
    assert db(tmp_path, "select cc_version, reminder_issued_at is not null from session") == [("2.1", 1)]


# ---- report_due after substantial work ---------------------------------------------------------------


def _work_block(calls: int, failed: int = 0) -> str:
    lines = [
        json.dumps({"type": "assistant", "message": {"content": [{"type": "tool_use", "id": f"t{i}"}]}})
        for i in range(calls)
    ]
    lines += [
        json.dumps({"type": "user", "message": {"content": [{"type": "tool_result", "is_error": True}]}})
        for _ in range(failed)
    ]
    return "\n".join(lines) + "\n"


def _append_and_capture(c: DaemonClient, path: Path, calls: int, failed: int = 0) -> None:
    with path.open("a", encoding="utf-8") as handle:
        handle.write(_work_block(calls, failed))
    c.call("capture", {"session_id": "s", "transcript_path": str(path)})


def _record_case(c: DaemonClient) -> None:
    record_case(c, session_id="s")


def test_report_due_after_five_tool_calls(tmp_path: Path, daemon: DaemonHandle) -> None:
    c = client(daemon)
    path = tmp_path / "w.jsonl"
    _append_and_capture(c, path, 4)
    assert c.call("report_due", {"session_id": "s"})["due"] is False
    _append_and_capture(c, path, 1)
    answer = c.call("report_due", {"session_id": "s"})
    assert answer["due"] is True and "substantial work (5 tool calls, 0 failed)" in answer["reason"]
    assert c.call("report_due", {"session_id": "s"})["due"] is False  # the reminder reset the counts
    _append_and_capture(c, path, 2)
    assert c.call("report_due", {"session_id": "s"})["due"] is False  # new work, below the threshold
    _append_and_capture(c, path, 3)
    assert c.call("report_due", {"session_id": "s"})["due"] is True
    rows = db(tmp_path, "select reason from event where type = 'report_reminded' order by at, rowid")
    assert len(rows) == 2 and all("substantial work" in r[0] for r in rows)
    assert db(tmp_path, "select reminder_issued_at is not null from session where id = 's'") == [(1,)]


def test_report_due_after_one_failed_result(tmp_path: Path, daemon: DaemonHandle) -> None:
    c = client(daemon)
    _append_and_capture(c, tmp_path / "w.jsonl", 0, 1)
    answer = c.call("report_due", {"session_id": "s"})
    assert answer["due"] is True and "(0 tool calls, 1 failed)" in answer["reason"]


def test_work_accumulates_over_captures_and_sessions_are_separate(tmp_path: Path, daemon: DaemonHandle) -> None:
    c = client(daemon)
    path = tmp_path / "w.jsonl"
    _append_and_capture(c, path, 3)
    _append_and_capture(c, path, 2)
    assert c.call("report_due", {"session_id": "other"})["due"] is False
    assert c.call("report_due", {"session_id": "s"})["due"] is True


def test_a_recorded_case_resets_the_work(tmp_path: Path, daemon: DaemonHandle) -> None:
    c = client(daemon)
    path = tmp_path / "w.jsonl"
    _append_and_capture(c, path, 6, 1)
    _record_case(c)
    assert c.call("report_due", {"session_id": "s"})["due"] is False
    _append_and_capture(c, path, 5)
    assert c.call("report_due", {"session_id": "s"})["due"] is True


def test_work_done_before_a_case_does_not_count_when_captured_later(tmp_path: Path, daemon: DaemonHandle) -> None:
    # The Stop capture runs at the end of the turn; the tool calls before the report must not trigger a reminder.
    c = client(daemon)
    path = tmp_path / "w.jsonl"
    path.write_text(_work_block(6, 1), encoding="utf-8")
    registration = {"session_id": "s", "cc_version": "2.1", "agent_type": "main", "transcript_path": str(path)}
    c.call("register_session", registration)
    _record_case(c)
    c.call("capture", {"session_id": "s", "transcript_path": str(path)})
    assert c.call("report_due", {"session_id": "s"})["due"] is False


def test_memory_rule_still_applies_next_to_the_work_rule(tmp_path: Path, daemon: DaemonHandle) -> None:
    c = client(daemon)
    report(c, tool="Agent", subagent_type="memory", phase="pre", ok=None)
    answer = c.call("report_due", {"session_id": "s"})
    assert answer["due"] is True and answer["reason"] == "memory was used but no case was recorded"
    assert c.call("report_due", {"session_id": "s"})["due"] is False
    rows = db(tmp_path, "select reason from event where type = 'report_reminded'")
    assert rows == [("memory was used but no case was recorded",)]


def test_session_evidence_captures_count_as_work(tmp_path: Path, daemon: DaemonHandle) -> None:
    c = client(daemon)
    path = tmp_path / "w.jsonl"
    path.write_text(_work_block(5), encoding="utf-8")
    registration = {"session_id": "s", "cc_version": "2.1", "agent_type": "main", "transcript_path": str(path)}
    c.call("register_session", registration)
    c.call("session_evidence", {"session_id": "s"})
    assert c.call("report_due", {"session_id": "s"})["due"] is True


# ---- report_due after consultations of the memory subagent ----------------------------------------------


def _consult(c: DaemonClient, tool_use_id: str, *, records_case: bool) -> None:
    """The hook reports of one ``Agent(subagent_type=memory)`` call and the memory subagent's tool calls inside it."""
    agent = {"tool": "Agent", "subagent_type": "memory", "agent_type": "reasoner", "tool_use_id": tool_use_id}
    report(c, **agent, phase="pre", ok=None)
    for phase in ("pre", "post"):
        report(c, tool="mcp__silly_questions__search", agent_type="memory", phase=phase)
    if records_case:
        _record_case(c)  # with the hook's pre report (HookedClient)
        report(c, tool="mcp__silly_questions__record_report", agent_type="memory")
        for phase in ("pre", "post"):  # a later write of the subagent is no consultation
            report(c, tool="mcp__silly_questions__propose_term", agent_type="memory", phase=phase)
    report(c, **agent)


def test_a_consultation_that_records_a_case_needs_no_reminder(tmp_path: Path, daemon: DaemonHandle) -> None:
    c = client(daemon)
    _consult(c, "toolu_a1", records_case=True)
    assert c.call("report_due", {"session_id": "s"})["due"] is False
    assert db(tmp_path, "select count(*) from event where type = 'report_reminded'") == [(0,)]


def test_a_consultation_without_a_case_makes_the_reminder_due(tmp_path: Path, daemon: DaemonHandle) -> None:
    c = client(daemon)
    _consult(c, "toolu_a1", records_case=False)
    answer = c.call("report_due", {"session_id": "s"})
    assert answer == {"due": True, "reason": "memory was used but no case was recorded"}
    assert db(tmp_path, "select reason from event where type = 'report_reminded'") == [(answer["reason"],)]


def test_a_later_consultation_without_a_case_is_due_again(daemon: DaemonHandle) -> None:
    c = client(daemon)
    _consult(c, "toolu_a1", records_case=True)
    _consult(c, "toolu_a2", records_case=False)
    assert c.call("report_due", {"session_id": "s"})["due"] is True


def test_a_question_followed_by_a_report_needs_no_reminder(daemon: DaemonHandle) -> None:
    c = client(daemon)
    _consult(c, "toolu_a1", records_case=False)  # the reasoner asks for missing knowledge
    _consult(c, "toolu_a2", records_case=True)  # and reports the task at the end
    assert c.call("report_due", {"session_id": "s"})["due"] is False


# ---- write authorization by the hook's pre report ------------------------------------------------------


def raw_client(h: DaemonHandle) -> DaemonClient:
    """A client that sends no hook reports of its own (unlike :func:`client`)."""
    return DaemonClient(h.socket_path, timeout_s=2.0)


def pre_report(c: DaemonClient, tool_use_id: str, **fields: Any) -> None:
    """The ``pre`` report the PreToolUse hook sends for a memory tool call; ``None`` drops a field."""
    report_fields = {
        "session_id": "s",
        "agent_type": "memory",
        "tool": "mcp__silly_questions__propose_term",
        "phase": "pre",
        "tool_use_id": tool_use_id,
        **fields,
    }
    c.call("report_tool_call", {k: v for k, v in report_fields.items() if v is not None})


def protocol_count(tmp_path: Path) -> int:
    return int(db(tmp_path, "select count(*) from protocol")[0][0])


@pytest.mark.parametrize("actor", ["memory", "curator", "human"])
def test_write_without_tool_use_id_is_rejected(tmp_path: Path, daemon: DaemonHandle, actor: str) -> None:
    c = raw_client(daemon)
    pre_report(c, "toolu_1", agent_type=actor)  # a matching report does not help without the id in ctx
    with pytest.raises(DaemonError) as e:
        c.call("propose_term", TERM, {**CTX, "actor": actor})
    assert (e.value.code, e.value.message) == ("rejected", "not authorized: no tool_use_id")
    assert protocol_count(tmp_path) == 0


def test_write_without_a_pre_report_is_rejected_after_a_bounded_wait(tmp_path: Path, daemon: DaemonHandle) -> None:
    c = raw_client(daemon)
    started = time.monotonic()
    with pytest.raises(DaemonError) as e:
        c.call("propose_term", TERM, {**CTX, "tool_use_id": "toolu_missing"})
    assert time.monotonic() - started >= server_module.REPORT_WAIT_S
    assert (e.value.code, e.value.message) == ("rejected", "not authorized: no hook report for this tool call")
    assert protocol_count(tmp_path) == 0


@pytest.mark.parametrize(
    ("fields", "reason"),
    [
        ({"agent_type": "reasoner"}, "the hook report is from another agent"),
        ({"agent_type": None}, "the hook report is from another agent"),
        ({"agent_type": "curator"}, "the hook report is from another agent"),
        ({"tool": "mcp__silly_questions__create_question"}, "the hook report is for another tool"),
        ({"tool": "Agent", "agent_type": "reasoner", "subagent_type": "memory"}, "the hook report is for another tool"),
        ({"phase": "post"}, "no hook report for this tool call"),
    ],
)
def test_write_with_a_mismatching_pre_report_is_rejected(
    tmp_path: Path, daemon: DaemonHandle, fields: dict[str, Any], reason: str
) -> None:
    c = raw_client(daemon)
    pre_report(c, "toolu_1", **fields)
    with pytest.raises(DaemonError) as e:
        c.call("propose_term", TERM, {**CTX, "tool_use_id": "toolu_1"})
    assert (e.value.code, e.value.message) == ("rejected", f"not authorized: {reason}")
    assert protocol_count(tmp_path) == 0


@pytest.mark.parametrize("actor", ["memory", "curator"])
def test_write_with_a_matching_pre_report_is_accepted_and_stamped(
    tmp_path: Path, daemon: DaemonHandle, actor: str
) -> None:
    c = raw_client(daemon)
    pre_report(c, "toolu_1", agent_type=actor, session_id="s9")
    c.call("propose_term", TERM, {**CTX, "actor": actor, "tool_use_id": "toolu_1", "session_id": "forged"})
    assert db(tmp_path, "select actor, session_id, agent_type from protocol") == [(actor, "s9", actor)]


def test_a_pre_report_arriving_within_the_wait_is_accepted(tmp_path: Path, daemon: DaemonHandle) -> None:
    def report_late() -> None:
        time.sleep(0.05)
        pre_report(raw_client(daemon), "toolu_late")

    reporter = threading.Thread(target=report_late)
    reporter.start()
    try:
        raw_client(daemon).call("propose_term", TERM, {**CTX, "tool_use_id": "toolu_late"})
    finally:
        reporter.join()
    assert protocol_count(tmp_path) == 1


# ---- failures after a committed write --------------------------------------------------------------


class ExplodingEmbedder(FakeEmbedder):
    """Fails like a GPU running out of memory on every text that contains ``explode``."""

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        if any("explode" in text for text in texts):
            raise RuntimeError("CUDA out of memory while embedding explode")
        return super().embed(texts)


def test_failed_indexing_after_the_write_returns_the_id_with_a_warning(
    tmp_path: Path, make_daemon: Callable[..., DaemonHandle], caplog: pytest.LogCaptureFixture
) -> None:
    c = client(make_daemon(embedder=ExplodingEmbedder(dim=8)))
    question = c.call(
        "create_question",
        {
            "template": "How do I explode the build?",
            "params_schema": {},
            "categories": [],
            "volatile": False,
            "why_no_existing": "empty store",
        },
        CTX,
    )
    assert question["warning"] == "post_write_failed: indexing"
    assert c.call("get", {"id": question["id"]})["template"] == "How do I explode the build?"
    alias = c.call(
        "map_alias",
        {"phrasing": "explode it", "question_id": question["id"], "mapped_by": "memory", "confidence": 0.9},
        CTX,
    )
    assert alias["warning"] == "post_write_failed: indexing" and alias["id"]
    case = record_case(c, "explode the build")
    assert case["warning"] == "post_write_failed: case indexing, case family"
    assert c.call("get", {"id": case["case"]})["task"] == "explode the build"
    rows = db(tmp_path, "select reason, payload_json from event where type = 'post_write_failed' order by rowid")
    assert [(r[0], json.loads(r[1])) for r in rows] == [
        ("indexing", {"op": "create_question", "target_id": question["id"], "error": "RuntimeError"}),
        ("indexing", {"op": "map_alias", "target_id": alias["id"], "error": "RuntimeError"}),
        ("indexing", {"op": "record_case", "target_id": case["case"], "error": "RuntimeError"}),
        ("family", {"op": "record_case", "target_id": case["case"], "error": "RuntimeError"}),
    ]
    assert "op=create_question status=post_write_failed step=indexing error=RuntimeError" in caplog.text
    assert "explode" not in caplog.text and "CUDA" not in caplog.text
    assert c.call("propose_term", TERM, CTX).startswith("term")  # writes without a failure keep their result


def test_failed_family_assignment_keeps_the_case_and_its_bookkeeping(
    tmp_path: Path, daemon: DaemonHandle, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(*args: Any, **kwargs: Any) -> str:
        raise RuntimeError("CUDA out of memory")

    monkeypatch.setattr(operations_module, "find_family", broken)
    c = client(daemon)
    report(c, tool="Agent", subagent_type="memory", phase="pre", ok=None)
    case = record_case(c, session_id="s")
    assert case["warning"] == "post_write_failed: case family"
    assert c.call("get", {"id": case["case"]})["kind"] == "case"
    assert c.call("report_due", {"session_id": "s"})["due"] is False  # the recorded case still covers the consultation
    assert db(tmp_path, "select reason, session_id from event where type = 'post_write_failed'") == [("family", "s")]


# ---- hint deadline of the client ---------------------------------------------------------------------

CLOCK_EPOCH = datetime(2026, 1, 1, tzinfo=UTC).timestamp()  # the fixed clock of make_ops
HINT_PROMPT = "which authentication does the billing api require"


def ops_write(ops: MemoryOperations, op: str, args: dict[str, Any], ctx: dict[str, Any] = CTX) -> Any:
    """A direct write with the hook's pre report, as ``HookedClient`` does over the socket."""
    tool_use_id = f"toolu_{op}_{len(ops._reports)}"
    report_fields = {"session_id": "w", "agent_type": "memory", "tool": f"mcp__silly_questions__{op}"}
    ops.handle("report_tool_call", {**report_fields, "phase": "pre", "tool_use_id": tool_use_id}, None)
    return ops.handle(op, args, {**ctx, "tool_use_id": tool_use_id})


def seed_ops_answer(ops: MemoryOperations) -> str:
    question = ops_write(
        ops,
        "create_question",
        {
            "template": "Which authentication does the billing api require?",
            "params_schema": {},
            "categories": [],
            "volatile": False,
            "why_no_existing": "empty store",
        },
    )
    _, answer = write_answer(Path(ops._settings.data_dir), question, "oauth")
    return answer.id


def event_count(ops: MemoryOperations, sql_where: str) -> int:
    return int(ops._conn.execute(f"select count(*) from event where {sql_where}").fetchone()[0])


def test_hint_past_the_client_deadline_is_silent_and_not_remembered(make_ops: Callable[..., MemoryOperations]) -> None:
    ops = make_ops([0.0], hint_threshold=0.0)
    answer = seed_ops_answer(ops)
    shown = ops.handle("hint", {"session_id": "s", "prompt": HINT_PROMPT, "deadline": CLOCK_EPOCH + 1}, None)
    assert answer in shown["text"] and ops._last_hint["s"] == [answer]
    late = ops.handle("hint", {"session_id": "s", "prompt": HINT_PROMPT, "deadline": CLOCK_EPOCH - 0.001}, None)
    assert late == {"text": None}
    assert event_count(ops, "type = 'shown_in_hint'") == 1  # only the hint that arrived
    assert event_count(ops, "type = 'hint_silent' and reason = 'timeout'") == 1
    assert ops._last_hint["s"] == []  # like every silent hint: nothing of the late one counts as shown


def test_hint_without_a_deadline_is_unchanged(make_ops: Callable[..., MemoryOperations]) -> None:
    ops = make_ops([0.0], hint_threshold=0.0)
    answer = seed_ops_answer(ops)
    assert answer in ops.handle("hint", {"session_id": "s", "prompt": HINT_PROMPT}, None)["text"]
    assert ops._last_hint["s"] == [answer] and event_count(ops, "type = 'shown_in_hint'") == 1
    with pytest.raises(InvalidRequest):
        ops.handle("hint", {"session_id": "s", "prompt": HINT_PROMPT, "deadline": "soon"}, None)


# ---- record_report ---------------------------------------------------------------------------------


def report_args(**changes: Any) -> dict[str, Any]:
    """A report with every section; the feedback names no item yet."""
    args: dict[str, Any] = {
        "case": case_args("fix the billing login", questions=[{**STEP, "user_input": "Login geht nicht"}]),
        "questions": [
            {
                "ref": "new:q1",
                "template": "Which authentication does the billing api require?",
                "params_schema": {},
                "categories": ["api"],
                "volatile": False,
                "why_no_existing": "empty store",
                "justification": "asked",
            }
        ],
        "aliases": [
            {"phrasing": "billing api login", "question": "new:q1", "confidence": 0.9, "justification": "same meaning"}
        ],
        "sources": [{"ref": "new:s1", "kind": "test", "location": "l", "trust": "high", "justification": "own test"}],
        "answers": [
            {
                "step": 1,
                "source": "new:s1",
                "context_values": {},
                "content": "The billing api requires an oauth bearer token",
                "verification": "self",
                "raw_capture_ids": [],
                "justification": "knowledge gained",
            }
        ],
        "hypotheses": [
            {
                "step": 1,
                "statement": "basic auth is enough",
                "context_values": {},
                "outcome": "refuted",
                "suspected_cause": "the api changed",
                "raw_capture_ids": [],
                "justification": "tested",
            }
        ],
    }
    return {**args, **changes}


def test_record_report_stores_indexes_and_confirms_everything(tmp_path: Path, daemon: DaemonHandle) -> None:
    c = client(daemon)
    [capture, _] = capture_two(tmp_path, c)
    args = report_args()
    args["answers"][0] |= {"verification": "logic", "raw_capture_ids": [capture]}
    result = c.call("record_report", args, REPORT_CTX)
    assert "warning" not in result
    question, [answer] = result["questions"]["new:q1"], result["answers"]
    assert answer["store"] == "main"
    items = c.call("search", {"question": "billing api login", "context": {}, "limit": 5})["items"]
    assert question in {item["question_id"] for item in items}
    for table, key in (("question", question), ("alias", result["aliases"][0]), ("case", result["case"])):
        assert db_vec_count(tmp_path, table, key) == 1, table
    assert db(tmp_path, "select item_id from event where type = 'confirmed'") == [(answer["id"],)]
    assert db(tmp_path, "select distinct session_id, agent_type from protocol where actor = 'memory'") == [
        ("hooked", "memory")
    ]


def test_only_logic_and_human_answers_of_a_report_are_confirmed(tmp_path: Path, daemon: DaemonHandle) -> None:
    c = client(daemon)
    [capture, _] = capture_two(tmp_path, c)
    args = report_args()
    [answer] = args["answers"]
    args["answers"] = [
        {**answer, "content": f"checked by {level}", "verification": level, "raw_capture_ids": [capture]}
        for level in ("logic", "human", "self")
    ]
    logic, human, _ = (written["id"] for written in c.call("record_report", args, REPORT_CTX)["answers"])
    confirmed = db(tmp_path, "select item_id, payload_json from event where type = 'confirmed' order by rowid")
    assert [(item, json.loads(payload)) for item, payload in confirmed] == [
        (logic, {"verification": "logic"}),
        (human, {"verification": "human"}),
    ]
    assert c.call("get", {"id": human})["stats"]["confirmed"] == {"human": 1}


def db_vec_count(tmp_path: Path, kind: str, key: str) -> int:
    conn = open_store(tmp_path / "memory.db", tmp_path / "quarantine.db", vector_dim=8)
    try:
        return int(conn.execute(f"select count(*) from vec_{kind} where key = ?", (key,)).fetchone()[0])
    finally:
        conn.close()


def test_a_report_covers_the_consultation_and_the_work_before_it(tmp_path: Path, daemon: DaemonHandle) -> None:
    c = client(daemon)
    report(c, tool="Agent", subagent_type="memory", phase="pre", ok=None)
    _append_and_capture(c, tmp_path / "t.jsonl", calls=5)
    c.call("record_report", report_args(), {**REPORT_CTX, "session_id": "s"})
    assert c.call("report_due", {"session_id": "s"})["due"] is False


def test_the_case_of_a_similar_report_joins_the_family(tmp_path: Path, daemon: DaemonHandle) -> None:
    c = client(daemon)
    for _ in range(2):
        c.call("record_report", report_args(), REPORT_CTX)
    assert db(tmp_path, "select count(*), count(distinct family_id) from task_case") == [(2, 1)]


def test_a_report_stays_stored_when_the_failure_events_cannot_be_written_either(
    tmp_path: Path, daemon: DaemonHandle, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    def broken(*args: Any, **kwargs: Any) -> None:
        raise sqlite3.OperationalError("disk full")

    [capture, _] = capture_two(tmp_path, client(daemon))
    monkeypatch.setattr(operations_module._Events, "record", broken)
    args = report_args(feedback=[{"item_id": "ans_x", "helped": "no", "verification": "self"}])
    args["answers"][0] |= {"verification": "logic", "raw_capture_ids": [capture]}
    result = client(daemon).call("record_report", args, REPORT_CTX)
    assert result["warning"] == "post_write_failed: answers[0] event, feedback[0] ans_x"
    assert "status=event_failed step=feedback error=OperationalError" in caplog.text


def test_report_feedback_is_recorded_and_an_unknown_item_only_warns(tmp_path: Path, daemon: DaemonHandle) -> None:
    c = client(daemon)
    first = c.call("record_report", report_args(), REPORT_CTX)
    result = c.call(
        "record_report",
        report_args(
            feedback=[
                {"item_id": first["answers"][0]["id"], "helped": "yes", "verification": "self"},
                {"item_id": "ans_typo", "helped": "no", "verification": "self"},
                {"item_id": first["case"], "helped": "no", "verification": "self"},
            ]
        ),
        REPORT_CTX,
    )
    assert result["warning"] == "post_write_failed: feedback[1] ans_typo"
    stats = c.call("get", {"id": first["answers"][0]["id"]})["stats"]
    assert stats["helped"] == {"self": 1} and stats["used"] == 1
    assert db(
        tmp_path, "select type, item_id, session_id from event where type in ('feedback', 'used') order by rowid"
    ) == [
        ("feedback", first["answers"][0]["id"], "hooked"),
        ("used", first["answers"][0]["id"], "hooked"),
        ("feedback", first["case"], "hooked"),
    ]


def test_failed_steps_after_a_report_name_their_entries_and_keep_the_writes(
    tmp_path: Path, make_daemon: Callable[..., DaemonHandle], monkeypatch: pytest.MonkeyPatch
) -> None:
    c = client(make_daemon(embedder=ExplodingEmbedder(dim=8)))
    first = c.call("record_report", report_args(), REPORT_CTX)

    def broken(*args: Any) -> None:
        raise sqlite3.OperationalError("disk full")

    monkeypatch.setattr(MemoryOperations, "_record_feedback", broken)
    args = report_args(feedback=[{"item_id": first["case"], "helped": "yes", "verification": "self"}])
    args["questions"][0]["template"] = "How do I explode the build?"
    result = c.call("record_report", args, REPORT_CTX)
    assert result["warning"] == f"post_write_failed: questions[0] indexing, feedback[0] {first['case']}"
    assert c.call("get", {"id": result["questions"]["new:q1"]})["template"] == "How do I explode the build?"
    rows = db(tmp_path, "select payload_json from event where type = 'post_write_failed' order by rowid")
    assert [json.loads(row[0])["op"] for row in rows] == ["create_question", "record_usage_feedback"]


LESSON = {
    "step": 1,
    "condition": "the api changes",
    "content": "old logins fail",
    "context_values": {"api": "billing"},
    "base_rate": 0.4,
    "verification": "self",
    "raw_capture_ids": [],
    "justification": "seen in this case",
}


def test_a_lesson_is_tested_by_a_later_report_and_read_with_its_evidence(
    make_ops: Callable[..., MemoryOperations],
) -> None:
    ops, start = make_ops([0.0]), datetime(2026, 1, 1, tzinfo=UTC)
    first = ops_write(ops, "record_report", report_args(lessons=[LESSON]), REPORT_CTX)
    assert "warning" not in first
    [lesson_id] = first["lessons"]
    assert ops._conn.execute("select key from vec_lesson").fetchall() == [(lesson_id,)]
    ops._write._clock = lambda: start + timedelta(hours=2)
    evidence = {
        "lesson": lesson_id,
        "stance": "contradicts",
        "began_at": "2026-01-01T01:00:00Z",
        "verification": "self",
        "raw_capture_ids": [],
        "justification": "tested in this case",
    }
    used = {"item_id": lesson_id, "helped": "yes", "verification": "self"}
    second = ops_write(ops, "record_report", report_args(lesson_evidence=[evidence], feedback=[used]), REPORT_CTX)
    assert "warning" not in second
    lesson = ops.handle("get", {"id": lesson_id}, None)
    assert lesson.pop("stats")["used"] == 1
    items = ops.handle("search", {"question": "the api changes", "context": {}, "limit": 10}, None)["items"]
    [found] = [item for item in items if item["id"] == lesson_id]
    assert (found["kind"], found["standing"]) == ("lesson", "untested")
    assert (found["supports"], found["contradicts"], found["base_rate"]) == (0, 0, 0.4)
    assert found["refuted_versions"] == 0
    assert ops.handle("get", {"id": lesson["question_id"]}, None)["active_lesson_ids"] == [lesson_id]
    assert all("standing" not in item for item in items if item["kind"] != "lesson")
    prompt = {"session_id": "s", "prompt": "the api changes, old logins fail"}
    ops._settings = replace(ops._settings, hint_threshold=0.0)
    assert f"- lesson {lesson_id}: the api changes (standing: untested)" in ops.handle("hint", prompt, None)["text"]
    assert event_count(ops, f"type = 'shown_in_hint' and item_id = '{lesson_id}'") == 1
    assert lesson == {
        "id": lesson_id,
        "kind": "lesson",
        "question_id": first["questions"]["new:q1"],
        "condition": "the api changes",
        "content": "old logins fail",
        "context": {"api": "billing"},
        "verification": "self",
        "standing": "untested",
        "supports": 0,
        "contradicts": 0,
        "uncounted": 1,
        "base_rate": 0.4,
        "status": "active",
        "version": 1,
        "supersedes": None,
        "recorded_at": "2026-01-01T00:00:00Z",
        "invalidated_at": None,
        "origin_case_ids": [first["case"]],
        "evidence_cases": [
            {
                "case_id": second["case"],
                "stance": "contradicts",
                "began_at": "2026-01-01T01:00:00Z",
                "verification": "self",
                "raw_capture_ids": [],
            }
        ],
        "previous_versions": [],
        "evidence": [first["case"]],
    }


def test_a_replaced_lesson_keeps_its_refutation_visible(make_ops: Callable[..., MemoryOperations]) -> None:
    ops, start = make_ops([0.0]), datetime(2026, 1, 1, tzinfo=UTC)
    first = ops_write(ops, "record_report", report_args(lessons=[LESSON]), REPORT_CTX)
    [old] = first["lessons"]
    ops._write._clock = lambda: start + timedelta(hours=2)
    capture = ops._write.append_raw_capture(
        WriteContext("hook", "s1", None, "session:s1", "automatic raw capture"),
        session_id="s1",
        kind="transcript",
        byte_start=0,
        byte_end=5,
        content="old logins work",
        language="en",
        redactions=[],
    )
    for minute in range(20):
        evidence = {
            "lesson": old,
            "stance": "contradicts",
            "began_at": f"2026-01-01T01:{minute:02}:00Z",
            "verification": "logic",
            "raw_capture_ids": [capture],
            "justification": "tested in this case",
        }
        ops_write(ops, "record_report", report_args(lesson_evidence=[evidence]), REPORT_CTX)
    assert ops.handle("get", {"id": old}, None)["evidence_cases"][0]["raw_capture_ids"] == [capture]
    question = first["questions"]["new:q1"]
    step = {**STEP, "question": question}
    args = report_args(lessons=[{**LESSON, "content": "tokens fail", "supersedes": old}], questions=[], answers=[])
    args |= {"sources": [], "aliases": [], "hypotheses": [], "case": {**args["case"], "questions": [step]}}
    second = ops_write(ops, "record_report", args, REPORT_CTX)
    [new] = second["lessons"]
    lesson = ops.handle("get", {"id": new}, None)
    assert (lesson["version"], lesson["standing"], lesson["supersedes"]) == (2, "untested", old)
    assert lesson["previous_versions"] == [
        {
            "id": old,
            "condition": "the api changes",
            "content": "old logins fail",
            "standing": "refuted",
            "supports": 0,
            "contradicts": 20,
            "base_rate": 0.4,
        }
    ]
    items = ops.handle("search", {"question": "the api changes", "context": {}, "limit": 50}, None)["items"]
    assert [(i["id"], i["refuted_versions"]) for i in items if i["kind"] == "lesson"] == [(new, 1)]
    assert ops.handle("get", {"id": question}, None)["active_lesson_ids"] == [new]
    [solved] = ops.handle("get", {"id": second["case"]}, None)["decomposition"]
    assert [(s["id"], s["status"]) for s in solved["solutions"]] == [(new, "active")]


def test_a_lesson_stays_stored_when_it_cannot_be_indexed(make_daemon: Callable[..., DaemonHandle]) -> None:
    c = client(make_daemon(embedder=ExplodingEmbedder(dim=8)))
    lesson = {**LESSON, "condition": "things explode"}
    result = c.call("record_report", report_args(lessons=[lesson]), REPORT_CTX)
    assert result["warning"] == "post_write_failed: lessons[0] indexing"
    assert c.call("get", {"id": result["lessons"][0]})["condition"] == "things explode"


def test_a_report_with_an_untrusted_source_puts_the_answer_into_quarantine(daemon: DaemonHandle) -> None:
    source = {"ref": "new:s1", "kind": "web_page", "location": "l", "trust": "low", "justification": "read"}
    result = client(daemon).call("record_report", report_args(sources=[source]), REPORT_CTX)
    assert result["answers"][0]["store"] == "quarantine"


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"extra": []}, "unknown arguments: ['extra']"),
        ({"answers": {}}, "answers: expected a list"),
        ({"answers": ["x"]}, "answers[0]: expected an object"),
        ({"answers": [{}]}, "answers[0]: missing argument: step"),
        ({"lessons": [{}]}, "lessons[0]: missing argument: step"),
        ({"lesson_evidence": [{}]}, "lesson_evidence[0]: missing argument: lesson"),
        ({"case": None}, "case: expected an object"),
        ({"case": case_args(criterion_set_at="yesterday")}, "case: invalid argument: criterion_set_at"),
        ({"case": case_args(raw_capture_ids="raw")}, "case: invalid argument: raw_capture_ids"),
        ({"feedback": [{"item_id": "a", "helped": "maybe", "verification": "self"}]}, "feedback[0]: invalid argument"),
        ({"feedback": [{"item_id": "a", "helped": "yes", "verification": "sure"}]}, "feedback[0]: invalid argument"),
    ],
)
def test_malformed_reports_are_invalid_and_name_the_place(
    tmp_path: Path, daemon: DaemonHandle, change: dict[str, Any], message: str
) -> None:
    with pytest.raises(DaemonError) as e:
        client(daemon).call("record_report", report_args(**change), REPORT_CTX)
    assert e.value.code == "invalid" and message in e.value.message
    assert protocol_count(tmp_path) == 0


def test_a_report_needs_a_case_and_names_a_malformed_case_question(daemon: DaemonHandle) -> None:
    c = client(daemon)
    with pytest.raises(DaemonError, match="missing argument: case"):
        c.call("record_report", {}, REPORT_CTX)
    args = report_args()
    args["case"]["questions"] = [{}]
    with pytest.raises(DaemonError, match=r"case: questions\[0\]: missing argument: (step|question|asked)"):
        c.call("record_report", args, REPORT_CTX)


def test_a_report_needs_the_hook_report_of_the_memory_agent_for_this_tool(tmp_path: Path, daemon: DaemonHandle) -> None:
    c = raw_client(daemon)
    with pytest.raises(DaemonError, match="no tool_use_id"):
        c.call("record_report", report_args(), REPORT_CTX)
    pre_report(c, "t1", tool="mcp__silly_questions__record_case")
    with pytest.raises(DaemonError, match="for another tool"):
        c.call("record_report", report_args(), {**REPORT_CTX, "tool_use_id": "t1"})
    pre_report(c, "t2", tool="mcp__silly_questions__record_report", agent_type="reasoner")
    with pytest.raises(DaemonError, match="from another agent"):
        c.call("record_report", report_args(), {**REPORT_CTX, "tool_use_id": "t2"})
    assert protocol_count(tmp_path) == 0


def test_the_evaluation_funnel_sees_a_bundled_report(tmp_path: Path, daemon: DaemonHandle) -> None:
    result = client(daemon).call("record_report", report_args(lessons=[LESSON]), {**REPORT_CTX, "session_id": "s-o"})
    conn = funnel_module.open_readonly(tmp_path)
    try:
        written = funnel_module._written(conn, ["s-o"])
    finally:
        conn.close()
    assert funnel_module._stored(written, ["old logins"])
    assert funnel_module._stored(written, ["OAUTH bearer"]) and result["hypotheses"][0] in written
