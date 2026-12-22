def c_to_k(c: float) -> float:
    if c < -273.15:
        raise ValueError(c)
    return c + 273.15


def k_to_c(k: float) -> float:
    if k < 0:
        raise ValueError(k)
    return k - 273.15
