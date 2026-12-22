class LFUCache:
    def __init__(self, capacity: int):
        self.capacity = capacity
        self.values: dict[int, int] = {}
        self.freq: dict[int, int] = {}
        self.last: dict[int, int] = {}
        self.clock = 0

    def _touch(self, key: int) -> None:
        self.clock += 1
        self.freq[key] = self.freq.get(key, 0) + 1
        self.last[key] = self.clock

    def get(self, key: int) -> int:
        if key not in self.values:
            return -1
        self._touch(key)
        return self.values[key]

    def put(self, key: int, value: int) -> None:
        if key not in self.values and len(self.values) >= self.capacity:
            victim = min(self.values, key=lambda k: (self.freq[k], self.last[k]))
            for d in (self.values, self.freq, self.last):
                del d[victim]
        self.values[key] = value
        self._touch(key)
