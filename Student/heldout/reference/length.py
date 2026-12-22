_METERS = {"mm": 0.001, "cm": 0.01, "m": 1.0, "km": 1000.0, "in": 0.0254, "ft": 0.3048}


def convert_length(value: float, from_unit: str, to_unit: str) -> float:
    if from_unit not in _METERS or to_unit not in _METERS:
        raise ValueError((from_unit, to_unit))
    return value * _METERS[from_unit] / _METERS[to_unit]
