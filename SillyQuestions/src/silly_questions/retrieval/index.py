"""Vector indexing: embeds searchable texts into the ``vec_*`` tables (full-text rows come from triggers)."""

import sqlite3

from silly_questions.retrieval.models import Embedder
from silly_questions.store.db import VecTable, vec_upsert

# Fixed internal SQL: which text of which row is embedded into which vector table.
_QUESTION_TEXT = "select template from question where id = ?"
_ALIAS_TEXT = "select phrasing from alias where id = ?"
_CASE_TEXT = "select task from task_case where id = ?"
_LESSON_TEXT = "select condition || ' ' || content from lesson where id = ?"


class Indexer:
    """Writes the embedding of a question template, alias phrasing, case task or lesson."""

    def __init__(self, conn: sqlite3.Connection, embedder: Embedder) -> None:
        self._conn = conn
        self._embedder = embedder

    def index_question(self, question_id: str) -> None:
        self._index("vec_question", _QUESTION_TEXT, question_id)

    def index_alias(self, alias_id: str) -> None:
        self._index("vec_alias", _ALIAS_TEXT, alias_id)

    def index_case(self, case_id: str) -> None:
        self._index("vec_case", _CASE_TEXT, case_id)

    def index_lesson(self, lesson_id: str) -> None:
        self._index("vec_lesson", _LESSON_TEXT, lesson_id)

    def _index(self, table: VecTable, text_sql: str, row_id: str) -> None:
        row = self._conn.execute(text_sql, (row_id,)).fetchone()
        if row is None:
            raise LookupError(f"cannot index unknown row {row_id!r} into {table}")
        [vector] = self._embedder.embed([str(row[0])])
        vec_upsert(self._conn, table, row_id, vector)
