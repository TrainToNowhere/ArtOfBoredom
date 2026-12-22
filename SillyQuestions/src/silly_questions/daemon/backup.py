"""Database backups with the SQLite online backup API (main and quarantine schema)."""

import os
import sqlite3
from datetime import UTC, datetime
from pathlib import Path

_SCHEMAS = (("main", "memory"), ("q", "quarantine"))


def backup(conn: sqlite3.Connection, dest_dir: Path, keep: int) -> Path:
    """Copy both schemas to ``dest_dir`` and keep the newest ``keep`` copies of each; returns the memory copy."""
    if keep < 1:
        raise ValueError("keep must be at least 1")
    dest_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
    memory_copy = dest_dir / f"memory-{stamp}.db"
    for schema, prefix in _SCHEMAS:
        target = dest_dir / f"{prefix}-{stamp}.db"
        copy = sqlite3.connect(target)
        try:
            conn.backup(copy, name=schema)
        finally:
            copy.close()
        os.chmod(target, 0o600)
        # Fixed-width UTC timestamps sort chronologically by name.
        for old in sorted(dest_dir.glob(f"{prefix}-*.db"))[:-keep]:
            old.unlink()
    return memory_copy
