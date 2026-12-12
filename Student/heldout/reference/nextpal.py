def next_palindrome(n: int) -> int:
    m = n + 1
    while str(m) != str(m)[::-1]:
        m += 1
    return m
