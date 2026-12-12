import re


def day_of_year(date: str) -> int:
    m = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})", date)
    if m is None:
        raise ValueError(date)
    y, mo, d = (int(g) for g in m.groups())
    leap = y % 4 == 0 and (y % 100 != 0 or y % 400 == 0)
    days = [31, 29 if leap else 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31]
    if not 1 <= mo <= 12 or not 1 <= d <= days[mo - 1]:
        raise ValueError(date)
    return sum(days[:mo - 1]) + d
