"""Settings for Silly Questions, read from the environment only."""

import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import get_args

from silly_questions.store.types import RunKind


@dataclass(frozen=True)
class Settings:
    data_dir: Path
    main_db: Path
    quarantine_db: Path
    socket_path: Path
    backup_dir: Path
    log_path: Path
    embedding_model: str
    reranker_model: str
    device: str
    vector_dim: int
    hint_max_chars: int = 600
    hint_max_items: int = 5
    hint_timeout_s: float = 1.5
    hint_threshold: float = 0.5
    stage1_limit: int = 50
    stage2_limit: int = 20
    exploration_slots: int = 2
    family_threshold: float = 0.85
    backup_keep: int = 7
    run_kind: RunKind = "real"


def load_settings(env: Mapping[str, str] | None = None) -> Settings:
    """Build settings from ``env`` (defaults to ``os.environ``)."""
    env = os.environ if env is None else env
    data_dir = Path(env["SQ_DATA_DIR"]) if "SQ_DATA_DIR" in env else Path(env["HOME"]) / ".local/share/silly-questions"
    run_kind = env.get("SQ_RUN_KIND", "real")
    if run_kind not in get_args(RunKind):
        raise ValueError(f"SQ_RUN_KIND must be one of {get_args(RunKind)}, got {run_kind!r}")
    return Settings(
        data_dir=data_dir,
        main_db=data_dir / "memory.db",
        quarantine_db=data_dir / "quarantine.db",
        socket_path=data_dir / "daemon.sock",
        backup_dir=data_dir / "backups",
        log_path=data_dir / "silly-questions.log",
        embedding_model=env.get("SQ_EMBEDDING_MODEL", "BAAI/bge-m3"),
        reranker_model=env.get("SQ_RERANKER_MODEL", "BAAI/bge-reranker-v2-m3"),
        device=env.get("SQ_DEVICE", "auto"),
        vector_dim=int(env.get("SQ_VECTOR_DIM", "1024")),
        run_kind=run_kind,  # type: ignore[arg-type]  # validated against RunKind above
    )
