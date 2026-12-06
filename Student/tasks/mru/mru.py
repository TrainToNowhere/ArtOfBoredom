"""Most-Recently-Used cache: evicts the MOST recently used key on overflow
(the exact semantic inversion of an LRU cache)."""


class MRUCache:
    def __init__(self, capacity: int):
        raise NotImplementedError

    def get(self, key: int) -> int:
        raise NotImplementedError

    def put(self, key: int, value: int) -> None:
        raise NotImplementedError
