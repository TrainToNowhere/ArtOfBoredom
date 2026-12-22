# Human review sample — self-distilled corpus (§12)

Check each pair: is the answer correct and does it match the prompt?
The suite verified it; this is the human channel against collapse.

## 1. task=anagram

**Prompt:** Design a function named `is_anagram` that accepts two parameters, `a` and `b`, both of which are strings. The function should return a boolean value indicating whether the two strings are anagrams of each other, ignoring any case sensitivity and spaces. Specifically, two strings are considered anagrams if they contain the same characters in the same quantities, disregarding letter case and any spaces within the strings. For instance, 'listen' and 'silent' should return true, as should 'aab' and 'abb'. Conversely, 'hello' and 'world' should return false. The function must accurately handle these edge cases and return the correct boolean value based on the comparison of the two input strings.

**Answer:**
```
def is_anagram(a, b):
    a = a.lower().replace(' ', '')
    b = b.lower().replace(' ', '')
    return sorted(a) == sorted(b)

```

## 2. task=hello

**Prompt:** Implement a function named `greet` that accepts a parameter `name` of type string. The function should return a string that concatenates 'Hello, ' with the value of `name`, followed by an exclamation mark. If `name` is an empty string, the function should return 'Hello, !'.

**Answer:**
```
def greet(name):
    if name == '':
        return 'Hello, !'
    else:
        return 'Hello, ' + name + '!'
```

## 3. task=json_path

**Prompt:** Develop a function named get_path that accepts three parameters: data (the source data structure), path (a sequence of keys and indices), and default (an optional value to return if the path is missing or out-of-bounds). The function should utilize dot notation for dictionary keys and integer indices for list access. It should return the value at the specified path within the data structure, or the default value if the path is not found or if an out-of-bounds index is accessed. If the path is empty, the function should return the data itself.

**Answer:**
```
def get_path(data, path, default=None):
    if not path:
        return data
    keys = path.split('.')
    current = data
    for key in keys:
        if isinstance(current, dict) and key in current:
            current = current[key]
        elif isinstance(current, list) and key.isdigit() and int(key) < len(current):
            current = current[int(key)]
        else:
            return default
    return current
```

## 4. task=lru

**Prompt:** Design an LRUCache(capacity) with a method get(key) that returns the value associated with the key if it exists, or -1 if the key is not found. Additionally, provide a method put(key, value) to store or update the value of a key, ensuring that the recency of each key is refreshed upon both retrieval and insertion operations.

**Answer:**
```
class Node:
    def __init__(self, key, value):
        self.key = key
        self.value = value
        self.prev = None
        self.next = None

class LRUCache:
    def __init__(self, capacity: int):
        self.capacity = capacity
        self.cache = {}
        self.head = Node(0, 0)
        self.tail = Node(0, 0)
        self.head.next = self.tail
        self.tail.prev = self.head

    def get(self, key: int) -> int:
        if key in self.cache:
            node = self.cache[key]
            self._move_to_head(node)
            return node.value
        return -1

    def put(self, key: int, value: int) -> None:
        if key in self.cache:
            node = self.cache[key]
            node.value = value
            self._move_to_head(node)
        else:
            if len(self.cache) >= self.capacity:
                tail_prev = self.tail.prev
                self.cache.pop(tail_prev.key)
                self._remove_node(tail_prev)
            new_node = Node(key, value)
            self.cache[key] = new_node
            self._add_to_head(new_node)

    def _move_to_head(self, node: Node) -> None:
        self._remove_node(node)
        self._add_to_head(node)

    de
```

## 5. task=palin

**Prompt:** Create a function named is_palindrome(s) that returns a boolean value indicating whether the input string s is a palindrome, ignoring case and non-alphanumeric characters. An empty string should be considered a palindrome.

**Answer:**
```
def is_palindrome(s):
    cleaned = ''.join(char.lower() for char in s if char.isalnum())
    return cleaned == cleaned[::-1]
```

## 6. task=rle

**Prompt:** Implement the encode(s) and decode(s) functions for run-length encoding (e.g., 'aaabbc' <-> '3a2b1c', handle multi-digit counts like '12a3b', and manage empty strings).

**Answer:**
```
def encode(s):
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

def decode(s):
    if not s:
        return ''
    result = ''
    i = 0
    while i < len(s):
        count = ''
        while i < len(s) and s[i].isdigit():
            count += s[i]
            i += 1
        result += int(count) * s[i]
        i += 1
    return result
```

## 7. task=tempconv

**Prompt:** Create functions c_to_f(c) and f_to_c(f) for converting temperatures between Celsius and Fahrenheit, ensuring accurate floating-point results (0C=32F, 100C=212F).

**Answer:**
```
def c_to_f(c):
    return c * 9/5 + 32

def f_to_c(f):
    return (f - 32) * 5/9
```

## 8. task=anagram

**Prompt:** Create a function named is_anagram that accepts two string parameters, a and b, and returns a boolean value. The function should determine if the two strings are anagrams of each other, disregarding case sensitivity and spaces. An anagram is defined as two words or phrases that contain the same characters in a different order. For instance, 'listen' and 'silent' should be considered anagrams, as should 'aab' and 'abb'. The function should return true if the strings are anagrams and false otherwise.

**Answer:**
```
def is_anagram(a, b):
    a = a.lower().replace(' ', '')
    b = b.lower().replace(' ', '')
    return sorted(a) == sorted(b)

```

## 9. task=hello

**Prompt:** Create a function named greet that accepts a parameter name of type string and returns a string. The function should return 'Hello, <name>!' if a name is provided, or 'Hello, !' if an empty string is given.

**Answer:**
```
def greet(name):
    if name == '':
        return 'Hello, !'
    else:
        return 'Hello, ' + name + '!'

```

## 10. task=json_path

**Prompt:** Design a function named get_path that accepts three parameters: data, path, and default. The function should support accessing nested dictionary keys using dot notation and integer indices for list elements. It should return the value at the specified path if it exists, otherwise, it should return the default value if provided. If the path is empty, the function should return the data itself. The function should handle missing keys and out-of-bounds indices gracefully by returning the default value.

**Answer:**
```
def get_path(data, path, default=None):
    if not path:
        return data
    keys = path.split('.')
    current = data
    for key in keys:
        if isinstance(current, dict) and key in current:
            current = current[key]
        elif isinstance(current, list) and key.isdigit() and int(key) < len(current):
            current = current[int(key)]
        else:
            return default
    return current
```

## 11. task=lru

**Prompt:** Design a class LRUCache with a constructor that accepts a parameter capacity. The class should have two methods: get(key) which returns the value associated with the key if it exists in the cache, or -1 if the key is not present. The put(key, value) method should insert the key-value pair into the cache, overwriting the value if the key already exists. Both get and put operations should refresh the recency of the accessed or modified key.

**Answer:**
```
class Node:
    def __init__(self, key, value):
        self.key = key
        self.value = value
        self.prev = None
        self.next = None

class DoublyLinkedList:
    def __init__(self):
        self.head = Node(None, None)
        self.tail = Node(None, None)
        self.head.next = self.tail
        self.tail.prev = self.head
        self.size = 0

    def add_to_head(self, node):
        node.prev = self.head
        node.next = self.head.next
        self.head.next.prev = node
        self.head.next = node
        self.size += 1

    def remove_node(self, node):
        node.prev.next = node.next
        node.next.prev = node.prev
        self.size -= 1

    def remove_from_tail(self):
        node = self.tail.prev
        self.remove_node(node)
        return node

    def is_empty(self):
        return self.size == 0

class LRUCache:
    def __init__(self, capacity: int):
        self.capacity = capacity
        self.cache = {}
        self.list = DoublyLinkedList()

    def get(self, key: int) -> int:
        if key not in self.cache:
            return -1
        node = self.cache[key]
        self.list.remove_node(node)
        self.list.add_to_head(node)
      
```

## 12. task=palin

**Prompt:** Implement is_palindrome(s) -> bool, disregarding case sensitivity and non-alphanumeric characters; consider an empty string as a palindrome.

**Answer:**
```
def is_palindrome(s: str) -> bool:
    normalized = ''.join(c.lower() for c in s if c.isalnum())
    return normalized == normalized[::-1]
```
