"""Function calling: a small registry, safe built-in tools, and a loader.

The model only sees JSON schemas. Execution stays here: arguments are validated
against the schema, handlers run in-process, exceptions become tool results
instead of crashes, and every output is capped so one chatty tool cannot eat
the context window it is supposed to help fill.

Built-ins are deliberately boring and local: clock, calculator, read/list/search
inside the workspace. There is no shell and no network access. To add your own,
point `TURNS_TOOLS_FILE` at a Python file that defines

    def register(registry):
        registry.add(Tool(name=..., description=..., parameters=..., handler=...))

or simply exposes `TOOLS = [Tool(...), ...]`.
"""

from __future__ import annotations

import ast
import importlib.util
import json
import math
import os
import re
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from .tokens import clip_text, estimate_text, human_tokens


class ToolError(RuntimeError):
    """A tool call that cannot be executed as asked."""


@dataclass
class Tool:
    name: str
    description: str
    parameters: dict[str, Any]
    handler: Callable[..., Any]
    max_tokens: int = 1500

    def spec(self) -> dict[str, Any]:
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.parameters,
            },
        }


class ToolRegistry:
    def __init__(self, workspace: Path, default_max_tokens: int = 1500):
        self.workspace = Path(workspace).resolve()
        self.default_max_tokens = default_max_tokens
        self._tools: dict[str, Tool] = {}

    # ------------------------------------------------------------- registry

    def add(self, tool: Tool) -> None:
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", tool.name):
            raise ToolError(f"invalid tool name: {tool.name!r}")
        self._tools[tool.name] = tool

    def remove(self, name: str) -> None:
        self._tools.pop(name, None)

    def names(self) -> list[str]:
        return sorted(self._tools)

    def specs(self) -> list[dict[str, Any]]:
        return [self._tools[name].spec() for name in self.names()]

    def describe(self) -> list[str]:
        lines = []
        for name in self.names():
            tool = self._tools[name]
            params = (tool.parameters or {}).get("properties") or {}
            arg_names = ", ".join(params) if params else "—"
            lines.append(f"{name}({arg_names})\n    {tool.description.strip().splitlines()[0]}")
        return lines

    # ---------------------------------------------------------------- calls

    def call(self, name: str, arguments: str | dict[str, Any] | None = None) -> str:
        """Run one tool call. Never raises: the model gets the error as a result."""
        tool = self._tools.get(name)
        if tool is None:
            return _error(f"unknown tool {name!r}; available: {', '.join(self.names()) or 'none'}")
        if isinstance(arguments, str):
            raw = arguments.strip()
            if not raw:
                args: dict[str, Any] = {}
            else:
                try:
                    args = json.loads(raw)
                except json.JSONDecodeError as exc:
                    return _error(f"arguments for {name} are not valid JSON: {exc}")
        elif arguments is None:
            args = {}
        elif isinstance(arguments, dict):
            args = dict(arguments)
        else:
            return _error(f"arguments for {name} must be a JSON object")
        if not isinstance(args, dict):
            return _error(f"arguments for {name} must be a JSON object")

        schema = tool.parameters or {}
        properties = schema.get("properties") or {}
        required = schema.get("required") or []
        missing = [key for key in required if key not in args]
        if missing:
            return _error(f"{name} is missing required argument(s): {', '.join(missing)}")
        if "properties" in schema:
            unknown = [key for key in args if key not in properties]
            if unknown:
                return _error(
                    f"{name} does not accept {', '.join(sorted(unknown))}; "
                    f"accepted: {', '.join(sorted(properties)) or 'no arguments'}"
                )

        try:
            result = tool.handler(**args)
        except ToolError as exc:
            return _error(str(exc))
        except TypeError as exc:
            return _error(f"bad arguments for {name}: {exc}")
        except Exception as exc:  # a tool must not take the turn down
            return _error(f"{type(exc).__name__}: {exc}")

        text = result if isinstance(result, str) else json.dumps(result, ensure_ascii=False)
        limit = tool.max_tokens or self.default_max_tokens
        if estimate_text(text) > limit:
            text = clip_text(text, limit, marker="") + (
                f"\n[output capped at ~{human_tokens(limit)} tokens by the runtime; "
                "ask for a narrower view if you need more]"
            )
        return text


# --------------------------------------------------------------- built-ins

DENY_PARTS = {".git", ".ssh", ".gnupg", "__pycache__", "node_modules"}
DENY_NAMES = {
    ".env",
    "credentials",
    "credentials.json",
    ".netrc",
    "id_rsa",
    "id_ed25519",
}
DENY_SUFFIXES = {".key", ".pem", ".p12", ".pfx"}
TEXT_SUFFIXES_SKIP = {
    ".png",
    ".jpg",
    ".jpeg",
    ".gif",
    ".webp",
    ".pdf",
    ".zip",
    ".gz",
    ".xz",
    ".so",
    ".o",
    ".pyc",
    ".db",
    ".sqlite",
    ".bin",
}


def _safe_path(workspace: Path, raw: str) -> Path:
    if not raw or "\x00" in raw:
        raise ToolError("empty or invalid path")
    candidate = Path(raw).expanduser()
    if not candidate.is_absolute():
        candidate = workspace / candidate
    try:
        resolved = candidate.resolve()
    except OSError as exc:
        raise ToolError(f"cannot resolve {raw!r}: {exc}") from exc
    if resolved != workspace and workspace not in resolved.parents:
        raise ToolError(f"path escapes the workspace: {raw!r}")
    if _denied(resolved):
        raise ToolError(f"path is private and not readable by tools: {raw!r}")
    return resolved


def _denied(path: Path) -> bool:
    for part in path.parts:
        if part in DENY_PARTS or part in DENY_NAMES:
            return True
        if part.startswith(".env"):
            return True
    return path.suffix.lower() in DENY_SUFFIXES


def _now() -> str:
    local = datetime.now().astimezone()
    return (
        f"{local.isoformat(timespec='seconds')}\n"
        f"unix {time.time():.0f}\n"
        f"timezone {local.tzname()} (UTC{local.strftime('%z')})"
    )


# A calculator that parses instead of evals. Whitelisted nodes only.
_ALLOWED_BINARY = {
    ast.Add: lambda a, b: a + b,
    ast.Sub: lambda a, b: a - b,
    ast.Mult: lambda a, b: a * b,
    ast.Div: lambda a, b: a / b,
    ast.FloorDiv: lambda a, b: a // b,
    ast.Mod: lambda a, b: a % b,
    ast.Pow: lambda a, b: a**b,
}
_ALLOWED_UNARY = {ast.UAdd: lambda a: +a, ast.USub: lambda a: -a}
_MATH = {
    "sqrt": math.sqrt,
    "log": math.log,
    "log2": math.log2,
    "log10": math.log10,
    "exp": math.exp,
    "sin": math.sin,
    "cos": math.cos,
    "tan": math.tan,
    "asin": math.asin,
    "acos": math.acos,
    "atan": math.atan,
    "atan2": math.atan2,
    "hypot": math.hypot,
    "floor": math.floor,
    "ceil": math.ceil,
    "abs": abs,
    "round": round,
    "min": min,
    "max": max,
}
_CONSTANTS = {"pi": math.pi, "e": math.e, "tau": math.tau}


def _eval_node(node: ast.AST) -> float:
    if isinstance(node, ast.Expression):
        return _eval_node(node.body)
    if isinstance(node, ast.Constant):
        if isinstance(node.value, bool) or not isinstance(node.value, (int, float)):
            raise ToolError("only numbers are allowed")
        return node.value
    if isinstance(node, ast.Name):
        if node.id in _CONSTANTS:
            return _CONSTANTS[node.id]
        raise ToolError(f"unknown name {node.id!r}")
    if isinstance(node, ast.UnaryOp) and type(node.op) in _ALLOWED_UNARY:
        return _ALLOWED_UNARY[type(node.op)](_eval_node(node.operand))
    if isinstance(node, ast.BinOp) and type(node.op) in _ALLOWED_BINARY:
        left = _eval_node(node.left)
        right = _eval_node(node.right)
        if isinstance(node.op, ast.Pow) and abs(right) > 1000:
            raise ToolError("exponent too large")
        return _ALLOWED_BINARY[type(node.op)](left, right)
    if isinstance(node, ast.Call):
        if not isinstance(node.func, ast.Name) or node.func.id not in _MATH:
            raise ToolError("only whitelisted math functions may be called")
        if node.keywords:
            raise ToolError("keyword arguments are not allowed")
        if len(node.args) > 4:
            raise ToolError("too many arguments")
        return _MATH[node.func.id](*(_eval_node(arg) for arg in node.args))
    raise ToolError(f"{type(node).__name__} is not allowed in calc")


def _calc(expression: str) -> str:
    if len(expression) > 500:
        raise ToolError("expression too long")
    try:
        tree = ast.parse(expression, mode="eval")
    except SyntaxError as exc:
        raise ToolError(f"invalid expression: {exc.msg}") from exc
    value = _eval_node(tree)
    if isinstance(value, float) and value.is_integer() and abs(value) < 1e16:
        return str(int(value))
    return repr(value) if isinstance(value, float) else str(value)


def _read_file(path: str, max_bytes: int = 32768, workspace: Path | None = None) -> str:
    if workspace is None:
        raise ToolError("registry has no workspace")
    resolved = _safe_path(workspace, path)
    if resolved.is_dir():
        raise ToolError(f"{path!r} is a directory; use list_dir or search")
    if not resolved.is_file():
        raise ToolError(f"no such file: {path!r}")
    max_bytes = max(1024, min(int(max_bytes), 262144))
    size = resolved.stat().st_size
    with resolved.open("rb") as handle:
        data = handle.read(max_bytes + 1)
    if b"\x00" in data[:4096]:
        raise ToolError(f"{path!r} looks like a binary file ({size} bytes)")
    truncated = len(data) > max_bytes
    text = data[:max_bytes].decode("utf-8", errors="replace")
    header = f"{resolved.relative_to(workspace)} ({size} bytes)"
    if truncated:
        header += f", first {max_bytes} shown"
    return f"{header}\n---\n{text}"


def _list_dir(path: str = ".", workspace: Path | None = None) -> str:
    if workspace is None:
        raise ToolError("registry has no workspace")
    resolved = _safe_path(workspace, path)
    if not resolved.is_dir():
        raise ToolError(f"not a directory: {path!r}")
    entries = []
    for entry in sorted(resolved.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower())):
        if entry.name.startswith(".") or entry.name in DENY_PARTS or entry.name in DENY_NAMES:
            continue
        try:
            if entry.is_dir():
                entries.append(f"{entry.name}/")
            else:
                entries.append(f"{entry.name}  ({entry.stat().st_size:,} bytes)")
        except OSError:
            entries.append(f"{entry.name}  (unreadable)")
    shown = entries[:200]
    more = "" if len(entries) <= 200 else f"\n[…{len(entries) - 200} more entries not shown]"
    return f"{resolved.relative_to(workspace) or '.'}/\n" + "\n".join(shown) + more


def _search(
    pattern: str,
    path: str = ".",
    max_results: int = 50,
    workspace: Path | None = None,
) -> str:
    if workspace is None:
        raise ToolError("registry has no workspace")
    if len(pattern) > 200:
        raise ToolError("pattern too long")
    try:
        regex = re.compile(pattern)
    except re.error as exc:
        raise ToolError(f"invalid regular expression: {exc}") from exc
    root = _safe_path(workspace, path)
    if root.is_file():
        files = [root]
    else:
        files = []
        for directory, dirnames, filenames in os.walk(root):
            dirnames[:] = [
                name
                for name in sorted(dirnames)
                if not name.startswith(".") and name not in DENY_PARTS
            ]
            for filename in sorted(filenames):
                candidate = Path(directory) / filename
                if (
                    filename.startswith(".")
                    or filename in DENY_NAMES
                    or candidate.suffix.lower() in TEXT_SUFFIXES_SKIP
                    or candidate.suffix.lower() in DENY_SUFFIXES
                ):
                    continue
                try:
                    if candidate.stat().st_size > 1_000_000:
                        continue
                except OSError:
                    continue
                files.append(candidate)
    max_results = max(1, min(int(max_results), 200))
    hits: list[str] = []
    scanned = 0
    file_cap = 5000
    for file_path in files:
        if scanned >= file_cap:
            break
        try:
            data = file_path.read_bytes()
        except OSError:
            continue
        if b"\x00" in data[:2048]:
            continue
        scanned += 1
        for number, line in enumerate(data.decode("utf-8", errors="replace").splitlines(), 1):
            if regex.search(line):
                relative = file_path.relative_to(workspace)
                snippet = clip_text(line.strip(), 60)
                hits.append(f"{relative}:{number}: {snippet}")
                if len(hits) >= max_results:
                    break
        if len(hits) >= max_results:
            break
    if not hits:
        return f"no matches for {pattern!r} in {path!r} ({scanned} files scanned)"
    stopped = scanned >= file_cap
    tail = "" if len(hits) < max_results else f"\n[stopped at {max_results} matches]"
    if stopped:
        tail += f"\n[stopped after scanning {scanned} files]"
    return "\n".join(hits) + tail


def builtin_tools(workspace: Path) -> list[Tool]:
    """The tools that exist without asking anyone's permission."""
    workspace = Path(workspace).resolve()
    return [
        Tool(
            name="now",
            description="Current local date, time, unix timestamp, and timezone.",
            parameters={"type": "object", "properties": {}},
            handler=_now,
            max_tokens=100,
        ),
        Tool(
            name="calc",
            description=(
                "Evaluate an arithmetic expression safely (numbers, + - * / // % **, "
                "sqrt/log/exp/trig/abs/round/min/max, pi/e/tau)."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "expression": {"type": "string", "description": "e.g. (3+4)*2**3"}
                },
                "required": ["expression"],
            },
            handler=_calc,
            max_tokens=200,
        ),
        Tool(
            name="read_file",
            description=(
                "Read a UTF-8 text file inside the workspace. Binary files, dotfiles, "
                "keys and credentials are refused; large files are cut."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Path relative to the workspace"},
                    "max_bytes": {
                        "type": "integer",
                        "description": "Bytes to read (default 32768, max 262144)",
                    },
                },
                "required": ["path"],
            },
            handler=lambda path, max_bytes=32768: _read_file(path, max_bytes, workspace),
            max_tokens=2500,
        ),
        Tool(
            name="list_dir",
            description="List files and directories inside the workspace.",
            parameters={
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Directory, default '.'"}
                },
            },
            handler=lambda path=".": _list_dir(path, workspace),
            max_tokens=900,
        ),
        Tool(
            name="search",
            description=(
                "Search text files in the workspace with a regular expression; "
                "returns path:line: text."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "pattern": {"type": "string", "description": "Python regular expression"},
                    "path": {"type": "string", "description": "File or directory, default '.'"},
                    "max_results": {"type": "integer", "description": "Default 50, max 200"},
                },
                "required": ["pattern"],
            },
            handler=lambda pattern, path=".", max_results=50: _search(
                pattern, path, max_results, workspace
            ),
            max_tokens=1500,
        ),
    ]


def load_custom_tools(path: str, registry: ToolRegistry) -> list[str]:
    """Import a user file and call its `register(registry)` or add its `TOOLS`."""
    file_path = Path(path).expanduser().resolve()
    if not file_path.is_file():
        raise ToolError(f"tools file not found: {file_path}")
    spec = importlib.util.spec_from_file_location("turns_custom_tools", file_path)
    if spec is None or spec.loader is None:
        raise ToolError(f"cannot import tools file: {file_path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    added: list[str] = []
    if hasattr(module, "register"):
        before = set(registry.names())
        module.register(registry)
        added.extend(sorted(set(registry.names()) - before))
    else:
        for tool in getattr(module, "TOOLS", []):
            registry.add(tool)
            added.append(tool.name)
    return added


def _error(message: str) -> str:
    return f"ERROR: {message}"
