_ONES = ["zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten",
         "eleven", "twelve", "thirteen", "fourteen", "fifteen", "sixteen", "seventeen",
         "eighteen", "nineteen"]
_TENS = ["", "", "twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety"]


def number_to_words(n: int) -> str:
    if not 0 <= n <= 999:
        raise ValueError(n)

    def below_100(m: int) -> str:
        if m < 20:
            return _ONES[m]
        tens, ones = divmod(m, 10)
        return _TENS[tens] + (f"-{_ONES[ones]}" if ones else "")

    hundreds, rest = divmod(n, 100)
    if not hundreds:
        return below_100(rest)
    words = f"{_ONES[hundreds]} hundred"
    return words + (f" and {below_100(rest)}" if rest else "")
