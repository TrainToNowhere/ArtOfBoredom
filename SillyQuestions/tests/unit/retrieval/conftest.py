import sqlite3
from collections.abc import Iterator, Mapping
from datetime import UTC, datetime
from itertools import count
from pathlib import Path
from typing import Any

import pytest

from silly_questions.retrieval.candidates import find_family
from silly_questions.retrieval.fakes import FakeEmbedder
from silly_questions.retrieval.index import Indexer
from silly_questions.store.db import open_store
from silly_questions.write.service import WriteContext, WriteService

CLOCK = datetime(2026, 12, 20, tzinfo=UTC)
FAMILY_THRESHOLD = 0.85


def _ctx(actor: Any = "memory", evidence: tuple[str, ...] = ()) -> WriteContext:
    return WriteContext(
        actor=actor,
        session_id="s",
        agent_type="memory",
        occasion="test",
        justification="needed for the test",
        evidence=evidence,
    )


class Store:
    """A populated test store: write helpers that also index, mirroring what the daemon does."""

    def __init__(self, conn: sqlite3.Connection, emb: FakeEmbedder) -> None:
        self.conn = conn
        self.emb = emb
        self.indexer = Indexer(conn, emb)
        counter = count()
        self.svc = WriteService(conn, clock=lambda: CLOCK, new_id=lambda prefix: f"{prefix}{next(counter)}")
        self._sources: dict[str, str] = {}

    def question(self, template: str, *, categories: tuple[str, ...] = (), volatile: bool = False) -> str:
        question_id = self.svc.create_question(
            _ctx(),
            template=template,
            params_schema={},
            categories=categories,
            volatile=volatile,
            why_no_existing="test",
        )
        self.indexer.index_question(question_id)
        return question_id

    def alias(self, phrasing: str, question_id: str) -> str:
        alias_id = self.svc.map_alias(
            _ctx(), phrasing=phrasing, question_id=question_id, mapped_by="human", confidence=1.0
        )
        self.indexer.index_alias(alias_id)
        return alias_id

    def answer(
        self,
        question_id: str,
        content: str,
        *,
        context: Mapping[str, Any] | None = None,
        valid_from: datetime | None = None,
        valid_to: datetime | None = None,
        verification: Any = "self",
        trust: Any = "high",
    ) -> str:
        if trust not in self._sources:
            self._sources[trust] = self.svc.create_source(_ctx(), kind="test", location=f"test:{trust}", trust=trust)
        source_id = self._sources[trust]
        return self.svc.record_answer(
            _ctx(evidence=(source_id,)),
            question_id=question_id,
            context_values=context or {},
            content=content,
            verification=verification,
            source_id=source_id,
            valid_from=valid_from,
            valid_to=valid_to,
        ).id

    def case(self, task: str, *, success_criterion: str | None = None, categories: tuple[str, ...] = ()) -> str:
        case_id = self.svc.record_case(
            _ctx(),
            task=task,
            language="en",
            decomposition=[],
            success_criterion=success_criterion,
            criterion_set_at=None,
            verifiability="none",
            outcome="open",
            verification="none",
            raw_capture_ids=[],
            categories=categories,
        )
        self.indexer.index_case(case_id)
        family = find_family(self.conn, self.emb, case_id, threshold=FAMILY_THRESHOLD)
        if family is not None:
            self.svc.assign_family(_ctx("service"), case_id=case_id, family_id=family)
        return case_id


@pytest.fixture
def store(tmp_path: Path) -> Iterator[Store]:
    conn = open_store(tmp_path / "m.db", tmp_path / "q.db", vector_dim=64)
    yield Store(conn, FakeEmbedder(dim=64))
    conn.close()
