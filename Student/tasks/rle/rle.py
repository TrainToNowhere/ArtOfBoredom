import re

def encode(s: str) -> str:
    if not s:
        return ''
    result = ''
    count = 1
    for i in range(1, len(s)):
        if s[i] == s[i-1]:
            count += 1
        else:
            result += str(count) + s[i-1]
            count = 1
    result += str(count) + s[-1]
    return result

def decode(s: str) -> str:
    if not s:
        return ''
    result = ''
    for match in re.finditer(r'(\d+)(\D)', s):
        result += int(match.group(1)) * match.group(2)
    return result