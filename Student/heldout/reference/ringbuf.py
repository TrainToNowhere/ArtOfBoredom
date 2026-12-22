from typing import Any


class RingBuffer:
    def __init__(self, capacity: int):
        if capacity < 1:
            raise ValueError(capacity)
        self.capacity = capacity
        self.data: list[Any] = []

    def append(self, x: Any) -> None:
        self.data.append(x)
        if len(self.data) > self.capacity:
            self.data.pop(0)

    def to_list(self) -> list:
        return list(self.data)

    def __len__(self) -> int:
        return len(self.data)

    def is_full(self) -> bool:
        return len(self.data) == self.capacity
