from pathlib import Path

import pytest

from gambler.kraken import KrakenError
from gambler.settings import REPO, load_settings


def test_defaults_and_overrides(tmp_path: Path) -> None:
    default = load_settings({"HOME": "/h"})
    assert default.data_dir == REPO / "data"
    assert default.memory_socket == Path("/h/.local/share/silly-questions/daemon.sock")
    assert default.memory_db == Path("/h/.local/share/silly-questions/memory.db")
    own = load_settings({"HOME": "/h", "GAMBLER_DATA_DIR": str(tmp_path), "SQ_DATA_DIR": "/m"})
    assert (own.book, own.memory_data_dir) == (tmp_path / "gambler.db", Path("/m"))


def test_the_kraken_binary_is_checked(tmp_path: Path) -> None:
    from dataclasses import replace

    settings = replace(load_settings({"HOME": "/h", "GAMBLER_DATA_DIR": str(tmp_path)}), kraken_binary=tmp_path / "no")
    with pytest.raises(KrakenError, match="make setup"):
        settings.kraken()
