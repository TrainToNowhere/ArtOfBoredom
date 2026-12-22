from typing import Any


class TTLCache:
    def __init__(self, ttl: float):
        self.ttl = ttl
        self.items: dict[Any, tuple[Any, float]] = {}
        self.now = float("-inf")

    def _advance(self, now: float) -> None:
        self.now = max(self.now, now)

    def set(self, key: Any, value: Any, now: float) -> None:
        self._advance(now)
        self.items[key] = (value, now)

    def get(self, key: Any, now: float, default: Any = None) -> Any:
        self._advance(now)
        if key in self.items:
            value, t = self.items[key]
            if now < t + self.ttl:
                return value
        return default

    def __len__(self) -> int:
        return sum(1 for _, t in self.items.values() if self.now < t + self.ttl)
