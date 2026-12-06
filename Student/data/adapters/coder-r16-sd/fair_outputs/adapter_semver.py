def compare_versions(v1, v2):
    def parse_version(version):
        return tuple(int(part) if part.isdigit() else part for part in version.split('.'))
    
    v1, v2 = parse_version(v1), parse_version(v2)
    for p1, p2 in zip(v1, v2):
        if p1 != p2:
            if isinstance(p1, str) or isinstance(p2, str):
                return -1 if p1 < p2 else 1
            return -1 if p1 < p2 else 1
    if len(v1) != len(v2):
        return -1 if len(v1) < len(v2) else 1
    return 0
