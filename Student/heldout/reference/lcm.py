from math import gcd


def lcm_all(nums: list[int]) -> int:
    if not nums or any(n <= 0 for n in nums):
        raise ValueError(nums)
    result = 1
    for n in nums:
        result = result * n // gcd(result, n)
    return result
