def rotate_clockwise(matrix: list[list]) -> list[list]:
    return [list(row) for row in zip(*matrix[::-1])]
