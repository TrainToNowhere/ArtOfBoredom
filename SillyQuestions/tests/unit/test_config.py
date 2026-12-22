import os
from pathlib import Path

import pytest

from silly_questions.config import load_settings


def test_paths_derive_from_data_dir(tmp_path: Path) -> None:
    s = load_settings({"SQ_DATA_DIR": str(tmp_path)})
    assert s.data_dir == tmp_path
    assert s.main_db == tmp_path / "memory.db"
    assert s.quarantine_db == tmp_path / "quarantine.db"
    assert s.socket_path == tmp_path / "daemon.sock"
    assert s.backup_dir == tmp_path / "backups"
    assert s.log_path == tmp_path / "silly-questions.log"
    assert (s.hint_max_chars, s.hint_max_items) == (600, 5)


def test_default_data_dir_is_user_local_share() -> None:
    s = load_settings({"HOME": "/home/x"})
    assert s.data_dir == Path("/home/x/.local/share/silly-questions")


def test_model_and_device_overrides() -> None:
    s = load_settings(
        {"SQ_DATA_DIR": "/tmp/sq", "SQ_EMBEDDING_MODEL": "m1", "SQ_RERANKER_MODEL": "m2", "SQ_DEVICE": "cpu"}
    )
    assert (s.embedding_model, s.reranker_model, s.device) == ("m1", "m2", "cpu")


def test_defaults_for_models_device_and_vector_dim() -> None:
    s = load_settings({"SQ_DATA_DIR": "/tmp/sq"})
    assert (s.embedding_model, s.reranker_model) == ("BAAI/bge-m3", "BAAI/bge-reranker-v2-m3")
    assert (s.device, s.vector_dim) == ("auto", 1024)


def test_vector_dim_override() -> None:
    s = load_settings({"SQ_DATA_DIR": "/tmp/sq", "SQ_VECTOR_DIM": "384"})
    assert s.vector_dim == 384


def test_env_defaults_to_os_environ(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setitem(os.environ, "SQ_DATA_DIR", str(tmp_path))
    assert load_settings().data_dir == tmp_path


def test_run_kind_defaults_to_real_and_accepts_evaluation() -> None:
    assert load_settings({"SQ_DATA_DIR": "/tmp/sq"}).run_kind == "real"
    assert load_settings({"SQ_DATA_DIR": "/tmp/sq", "SQ_RUN_KIND": "evaluation"}).run_kind == "evaluation"


def test_run_kind_rejects_unknown_values() -> None:
    with pytest.raises(ValueError, match="SQ_RUN_KIND"):
        load_settings({"SQ_DATA_DIR": "/tmp/sq", "SQ_RUN_KIND": "prod"})
