import dataclasses

import pytest

from silly_questions.store.types import Redaction


def test_redaction_is_frozen() -> None:
    r = Redaction(kind="token", start=1, end=4)
    with pytest.raises(dataclasses.FrozenInstanceError):
        r.start = 2  # type: ignore[misc]
