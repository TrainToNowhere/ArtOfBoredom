def flatten_dict(d: dict, sep: str = ".") -> dict:
    out: dict = {}

    def walk(node: dict, prefix: str) -> None:
        for key, value in node.items():
            full = f"{prefix}{sep}{key}" if prefix else key
            if isinstance(value, dict) and value:
                walk(value, full)
            else:
                out[full] = value

    walk(d, "")
    return out
