"""Frozen copies of the memory for evaluation runs."""

import os
import sqlite3
from contextlib import closing
from pathlib import Path

from silly_questions.config import Settings


def snapshot(settings: Settings, dest_dir: Path) -> Path:
    """Copy ``memory.db`` and ``quarantine.db`` consistently (SQLite backup API) into ``dest_dir``.

    ``dest_dir`` is created owner-only and must not hold a store yet. Returns ``dest_dir``, which is a data directory
    that a daemon can open. The source is only read.
    """
    dest_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    for source, name in ((settings.main_db, "memory.db"), (settings.quarantine_db, "quarantine.db")):
        target = dest_dir / name
        if target.exists():
            raise FileExistsError(f"{target} already exists; a snapshot never overwrites")
        with (
            closing(sqlite3.connect(f"file:{source}?mode=ro", uri=True)) as src,
            closing(sqlite3.connect(target)) as dst,
        ):
            src.backup(dst)
        os.chmod(target, 0o600)
    return dest_dir
