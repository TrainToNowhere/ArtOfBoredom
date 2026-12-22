"""``python -m silly_questions.daemon``: load the real models once and serve until SIGTERM/SIGINT."""

import logging
import os
import signal
import sys
import threading

from silly_questions.config import load_settings
from silly_questions.daemon.server import DaemonAlreadyRunning, ensure_data_dir, serve
from silly_questions.retrieval.models_st import load_embedder, load_reranker


def main() -> int:
    os.umask(0o077)  # database, log and pid files are owner-only
    settings = load_settings()
    ensure_data_dir(settings.data_dir)
    logging.basicConfig(
        filename=settings.log_path, level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s"
    )
    stop = threading.Event()
    for number in (signal.SIGTERM, signal.SIGINT):
        signal.signal(number, lambda *_: stop.set())
    try:
        embedder = load_embedder(settings.embedding_model, settings.device)
        reranker = load_reranker(settings.reranker_model, settings.device)
        serve(settings, embedder, reranker, stop)
    except DaemonAlreadyRunning as exc:
        logging.getLogger("silly_questions.daemon").error("start refused: %s", exc)
        print(f"start refused: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
