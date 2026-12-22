import re

def compare_versions(v1: str, v2: str) -> int:
    def parse_version(version: str):
        parts = re.split(r'([0-9]+|[a-zA-Z]+)', version)
        return [int(part) if part.isdigit() else part for part in parts]

    v1_parts = parse_version(v1)
    v2_parts = parse_version(v2)

    # Compare major, minor, and patch components
    for i in range(3):
        if v1_parts[i] < v2_parts[i]:
            return -1
        elif v1_parts[i] > v2_parts[i]:
            return 1

    # Compare prerelease suffixes if they exist
    if len(v1_parts) > 3 and len(v2_parts) > 3:
        prerelease1 = v1_parts[3]
        prerelease2 = v2_parts[3]
        if prerelease1 == prerelease2:
            return 0
        elif prerelease1 < prerelease2:
            return -1
        else:
            return 1
    elif len(v1_parts) > 3:
        return -1
    elif len(v2_parts) > 3:
        return 1
    else:
        return 0