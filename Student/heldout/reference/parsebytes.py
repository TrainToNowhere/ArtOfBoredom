import math
import re

_UNITS = {"": 1, "B": 1, "KB": 10 ** 3, "MB": 10 ** 6, "GB": 10 ** 9,
          "KiB": 2 ** 10, "MiB": 2 ** 20, "GiB": 2 ** 30}


def parse_bytes(text: str) -> int:
    m = re.fullmatch(r"(\d+(?:\.\d+)?) ?([A-Za-z]*)", text)
    if m is None or m.group(2) not in _UNITS:
        raise ValueError(text)
    return math.floor(float(m.group(1)) * _UNITS[m.group(2)])
