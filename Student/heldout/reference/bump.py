def bump_version(version: str, part: str) -> str:
    order = ["major", "minor", "patch"]
    if part not in order:
        raise ValueError(part)
    nums = [int(p) for p in version.split(".")] + [0, 0, 0]
    nums = nums[:3]
    i = order.index(part)
    nums[i] += 1
    for j in range(i + 1, 3):
        nums[j] = 0
    return ".".join(str(n) for n in nums)
