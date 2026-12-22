def get_path(data, path: str, default=None):
    if not path:
        return data
    keys = path.split('.').copy()
    current = data
    for key in keys:
        if isinstance(current, dict) and key in current:
            current = current[key]
        elif isinstance(current, list) and key.isdigit() and int(key) < len(current):
            current = current[int(key)]
        else:
            return default
    return current