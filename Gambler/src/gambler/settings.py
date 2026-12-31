"""Where things are. Everything of the running system lives in one data folder."""

import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from silly_questions.config import load_settings as load_memory_settings

from gambler.kraken import Kraken

REPO = Path(__file__).resolve().parents[2]


@dataclass(frozen=True)
class Settings:
    data_dir: Path
    memory_data_dir: Path
    memory_socket: Path
    memory_db: Path
    memory_repo: Path = REPO.parent / "SillyQuestions"
    kraken_binary: Path = REPO / ".tools" / "kraken"
    markets_file: Path = REPO / "config" / "markets.json"

    @property
    def book(self) -> Path:
        return self.data_dir / "gambler.db"

    @property
    def vectors(self) -> Path:
        return self.data_dir / "vectors.db"

    def kraken(self) -> Kraken:
        return Kraken(self.kraken_binary, self.data_dir / "kraken")


def load_settings(env: Mapping[str, str] | None = None) -> Settings:
    env = os.environ if env is None else env
    memory = load_memory_settings(env)
    return Settings(
        data_dir=Path(env.get("GAMBLER_DATA_DIR", REPO / "data")).absolute(),
        memory_data_dir=memory.data_dir.absolute(),
        memory_socket=memory.socket_path.absolute(),
        memory_db=memory.main_db.absolute(),
    )
