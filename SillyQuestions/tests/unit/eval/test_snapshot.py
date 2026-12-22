from pathlib import Path

import pytest

from silly_questions.config import load_settings
from silly_questions.eval.snapshot import snapshot
from silly_questions.store.db import open_store


def test_snapshot_is_isolated_from_source(tmp_path: Path) -> None:
    src = load_settings({"SQ_DATA_DIR": str(tmp_path / "src"), "SQ_VECTOR_DIM": "4"})
    src.data_dir.mkdir(parents=True)
    open_store(src.main_db, src.quarantine_db, vector_dim=4).close()
    copy_dir = snapshot(src, tmp_path / "copy")
    c = open_store(copy_dir / "memory.db", copy_dir / "quarantine.db", vector_dim=4)
    c.execute("insert into category(id, name, created_at) values ('k1','x','2026-01-01T00:00:00Z')")
    c.close()
    s = open_store(src.main_db, src.quarantine_db, vector_dim=4)
    assert s.execute("select count(*) from category").fetchone()[0] == 0
    s.close()


def test_snapshot_keeps_content_of_both_files_and_never_overwrites(tmp_path: Path) -> None:
    src = load_settings({"SQ_DATA_DIR": str(tmp_path / "src"), "SQ_VECTOR_DIM": "4"})
    src.data_dir.mkdir(parents=True)
    conn = open_store(src.main_db, src.quarantine_db, vector_dim=4)
    conn.execute("insert into category(id, name, created_at) values ('k1','x','2026-01-01T00:00:00Z')")
    conn.execute("insert into q.memory_item(id, kind, created_at) values ('m1','answer','2026-01-01T00:00:00Z')")
    conn.close()
    copy_dir = snapshot(src, tmp_path / "copy")
    c = open_store(copy_dir / "memory.db", copy_dir / "quarantine.db", vector_dim=4)
    assert c.execute("select count(*) from category").fetchone()[0] == 1
    assert c.execute("select count(*) from q.memory_item").fetchone()[0] == 1
    c.close()
    assert oct((copy_dir / "memory.db").stat().st_mode & 0o777) == "0o600"
    with pytest.raises(FileExistsError):
        snapshot(src, copy_dir)
