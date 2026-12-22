from collections.abc import Iterator
from datetime import UTC, datetime
from itertools import count
from pathlib import Path

import pytest

from silly_questions.store.db import open_store
from silly_questions.write.service import WriteService

NOW = datetime(2026, 12, 22, tzinfo=UTC)


@pytest.fixture
def svc(tmp_path: Path) -> Iterator[WriteService]:
    conn = open_store(tmp_path / "m.db", tmp_path / "q.db", vector_dim=4)
    n = count()
    yield WriteService(conn, clock=lambda: NOW, new_id=lambda prefix: f"{prefix}{next(n)}")
    conn.close()
