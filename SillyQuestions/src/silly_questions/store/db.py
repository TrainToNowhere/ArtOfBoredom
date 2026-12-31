"""SQLite store: connection setup, migrations, transactions and vector helpers."""

import sqlite3
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Literal, get_args

import sqlite_vec  # type: ignore[import-untyped]

SCHEMA_VERSION = 4
# schema.sql creates version 1; each later version is one step here, so an existing store is migrated in place.
_MIGRATIONS: dict[int, str] = {
    2: "alter table task_case add column follows text references task_case(id);",  # the case a follow-up continues
    # The solution path: the question as it was asked, what raised it, and what was tried and found for this step.
    3: """
alter table case_question add column asked text;
alter table case_question add column user_input text;
alter table hypothesis add column position integer;
create trigger hypothesis_position_immutable before update of position on hypothesis
when new.position is not old.position
begin select raise(abort, 'hypothesis content is immutable'); end;
create table case_origin ( -- the solutions that led to a question: of a step of the case or of a question before it
    case_id text not null references task_case(id),
    position integer not null,
    parent_position integer,
    parent_question_id text references question(id),
    check ((parent_position is null) <> (parent_question_id is null))
);
create index idx_case_origin_case on case_origin(case_id);
create table case_solution (
    case_id text not null references task_case(id),
    position integer not null,
    item_id text not null, -- an answer (also one in quarantine, so no foreign key) or a case
    new integer not null check (new in (0, 1)),
    primary key (case_id, position, item_id)
);
""",
    # Lessons: a rule "when condition, then content", the cases that shaped it and the later cases that tested it.
    # Nothing wrote the table before; the first statements stop the migration if it holds rows nevertheless.
    4: """
create temp table no_lessons (n integer check (n = 0));
insert into no_lessons select count(*) from lesson;
drop table no_lessons;
alter table lesson add column question_id text references question(id);
alter table lesson add column condition text not null default '';
alter table lesson add column base_rate real not null default 0.5 check (base_rate > 0 and base_rate < 1);
alter table lesson add column status text not null default 'active' check (status in ('active','invalidated'));
alter table lesson add column invalidated_at text;
alter table lesson add column supersedes text references lesson(id);
create index idx_lesson_question on lesson(question_id);
create trigger lesson_rule_immutable before update on lesson
when new.question_id is not old.question_id or new.condition is not old.condition
    or new.base_rate is not old.base_rate or new.supersedes is not old.supersedes
begin select raise(abort, 'lesson content is immutable'); end;
create table lesson_origin ( -- the cases that shaped the lesson: they are no evidence for it
    lesson_id text not null references lesson(id),
    case_id text not null references task_case(id),
    primary key (lesson_id, case_id)
);
create table lesson_evidence (
    lesson_id text not null references lesson(id),
    case_id text not null references task_case(id),
    stance text not null check (stance in ('supports','contradicts')),
    began_at text not null, -- when the situation began that tested the lesson
    verification text not null check (verification in ('logic','human','self','none')),
    recorded_at text not null,
    primary key (lesson_id, case_id)
);
create trigger lesson_origin_no_update before update on lesson_origin
begin select raise(abort, 'lesson_origin is append-only'); end;
create trigger lesson_origin_no_delete before delete on lesson_origin
begin select raise(abort, 'lesson_origin is append-only'); end;
create trigger lesson_evidence_no_update before update on lesson_evidence
begin select raise(abort, 'lesson_evidence is append-only'); end;
create trigger lesson_evidence_no_delete before delete on lesson_evidence
begin select raise(abort, 'lesson_evidence is append-only'); end;
create virtual table fts_lesson using fts5(id unindexed, text);
create trigger lesson_fts after insert on lesson begin
    insert into fts_lesson(id, text) values (new.id, new.condition || ' ' || new.content); end;
""",
}

VecTable = Literal["vec_question", "vec_alias", "vec_case", "vec_lesson"]
_VEC_TABLES: frozenset[str] = frozenset(get_args(VecTable))
_SCHEMA_FILE = Path(__file__).with_name("schema.sql")


def open_store(main_path: Path, quarantine_path: Path, *, vector_dim: int) -> sqlite3.Connection:
    """Open (and migrate) the main store with the quarantine file attached as schema ``q``."""
    conn = sqlite3.connect(main_path, isolation_level=None, check_same_thread=False)
    conn.execute("pragma foreign_keys = on")
    # REPLACE deletes the old row; the append-only delete triggers only fire for that with recursive triggers.
    conn.execute("pragma recursive_triggers = on")
    conn.enable_load_extension(True)
    sqlite_vec.load(conn)
    conn.enable_load_extension(False)
    conn.execute("attach database ? as q", (str(quarantine_path),))
    _migrate(conn, vector_dim)
    return conn


def _migrate(conn: sqlite3.Connection, vector_dim: int) -> None:
    version = conn.execute("pragma user_version").fetchone()[0]
    if version >= SCHEMA_VERSION:
        return
    script = "" if version else _SCHEMA_FILE.read_text(encoding="utf-8").replace("{VECTOR_DIM}", str(int(vector_dim)))
    steps = "\n".join(_MIGRATIONS[v] for v in range(max(version, 1) + 1, SCHEMA_VERSION + 1))
    conn.executescript(f"begin immediate;\n{script}\n{steps}\npragma user_version = {SCHEMA_VERSION};\ncommit;")


@contextmanager
def transaction(conn: sqlite3.Connection) -> Iterator[None]:
    """Run a block in one ``BEGIN IMMEDIATE`` transaction; nested use joins the outer one."""
    if conn.in_transaction:
        yield
        return
    conn.execute("begin immediate")
    try:
        yield
    except BaseException:
        conn.execute("rollback")
        raise
    conn.execute("commit")


def _check_table(table: str) -> None:
    if table not in _VEC_TABLES:
        raise ValueError(f"unknown vector table: {table!r}")


def vec_upsert(conn: sqlite3.Connection, table: VecTable, key: str, vector: Sequence[float]) -> None:
    _check_table(table)
    blob = sqlite_vec.serialize_float32(list(vector))
    with transaction(conn):
        conn.execute(f"delete from {table} where key = ?", (key,))  # noqa: S608 - table checked by _check_table
        conn.execute(f"insert into {table}(key, embedding) values (?, ?)", (key, blob))  # noqa: S608 - same


def vec_knn(conn: sqlite3.Connection, table: VecTable, vector: Sequence[float], k: int) -> list[tuple[str, float]]:
    """Return up to ``k`` (key, cosine distance) pairs, nearest first."""
    _check_table(table)
    blob = sqlite_vec.serialize_float32(list(vector))
    rows = conn.execute(
        f"select key, distance from {table} where embedding match ? and k = ? order by distance",  # noqa: S608 - same
        (blob, k),
    ).fetchall()
    return [(str(key), float(distance)) for key, distance in rows]
