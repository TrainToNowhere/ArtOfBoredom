"""Integrity check of the evaluation inputs around every headless run.

Runs are not sandboxed: an agent could edit the checkers, task files, reference solutions or the pristine workspaces
by absolute path and so fake its own success. ``fingerprint`` hashes those trees (sorted relative paths plus bytes,
SHA-256; ``__pycache__`` directories and ``*.pyc`` files are ignored); the harness compares it before and after each
run.
"""

import hashlib
from pathlib import Path

WATCHED = ("checkers", "tasks", "solutions", "workspaces")


class IntegrityError(RuntimeError):
    """The evaluation inputs changed during a run; later results would be untrustworthy."""


def _tree_digest(root: Path) -> str:
    digest = hashlib.sha256()
    if root.is_dir():
        for path in sorted(p for p in root.rglob("*") if not _ignored(p.relative_to(root))):
            relative = path.relative_to(root).as_posix().encode()
            digest.update(len(relative).to_bytes(8, "big") + relative)
            if path.is_file():
                digest.update(b"F" + path.read_bytes())
            else:
                digest.update(b"D")
    else:
        digest.update(b"missing")
    return digest.hexdigest()


def _ignored(relative: Path) -> bool:
    return "__pycache__" in relative.parts or relative.suffix == ".pyc"


def fingerprint(eval_root: Path) -> dict[str, str]:
    """One content hash per watched top-level folder of ``eval_root``."""
    return {name: _tree_digest(eval_root / name) for name in WATCHED}


def changed(before: dict[str, str], after: dict[str, str]) -> list[str]:
    """The names of the top-level folders whose hash differs (never their content)."""
    return [name for name in WATCHED if before[name] != after[name]]
