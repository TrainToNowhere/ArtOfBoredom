import re
from itertools import groupby


def squash(s: str) -> str:
    return "".join(f"{ch}{len(list(run))}" for ch, run in groupby(s))


def unsquash(s: str) -> str:
    return "".join(ch * int(n) for ch, n in re.findall(r"(\D)(\d+)", s))
