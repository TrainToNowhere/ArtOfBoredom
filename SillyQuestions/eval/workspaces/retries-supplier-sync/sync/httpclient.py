"""Small HTTP client shared by our integration services (copied into each service, not packaged)."""

import time
from collections.abc import Callable

Transport = Callable[[str, bytes | None], bytes]


class TransportError(Exception):
    """The request failed in a way that may succeed when repeated (timeout, connection reset, HTTP 5xx)."""


class Client:
    def __init__(self, transport: Transport, *, retries: int, backoff_s: float = 0.0) -> None:
        if retries < 1:
            raise ValueError("retries must be at least 1")
        self._transport = transport
        self._retries = retries
        self._backoff_s = backoff_s

    def request(self, url: str, body: bytes | None = None) -> bytes:
        for attempt in range(1, self._retries + 1):
            try:
                return self._transport(url, body)
            except TransportError:
                if attempt == self._retries:
                    raise
                time.sleep(self._backoff_s * attempt)
        raise AssertionError("unreachable")
