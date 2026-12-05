import json
import tempfile
import unittest
from pathlib import Path

from turns.tools import (
    Tool,
    ToolRegistry,
    builtin_tools,
    load_custom_tools,
)


def payload(**values) -> str:
    return json.dumps(values)


class RegistryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.workspace = Path(self.tmp.name)
        self.registry = ToolRegistry(self.workspace)
        for tool in builtin_tools(self.workspace):
            self.registry.add(tool)

    def tearDown(self):
        self.tmp.cleanup()

    def call(self, name, arguments=None):
        return self.registry.call(name, arguments)

    def test_unknown_tool(self):
        result = self.call("nope")
        self.assertIn("ERROR", result)
        self.assertIn("available", result)

    def test_no_argument_tool_rejects_arguments(self):
        result = self.call("now", payload(timezone="UTC"))
        self.assertIn("does not accept timezone", result)
        self.assertIn("no arguments", result)

    def test_bad_json(self):
        self.assertIn("not valid JSON", self.call("calc", "{oops"))

    def test_non_object_arguments(self):
        self.assertIn("JSON object", self.call("calc", "[1, 2]"))
        self.assertIn("JSON object", self.call("calc", [1, 2]))

    def test_missing_required_argument(self):
        self.assertIn("missing required", self.call("calc", payload()))

    def test_unknown_argument(self):
        result = self.call("calc", payload(expression="1+1", surprise=True))
        self.assertIn("does not accept surprise", result)

    def test_specs_are_function_schemas(self):
        specs = self.registry.specs()
        self.assertTrue(specs)
        for spec in specs:
            self.assertEqual(spec["type"], "function")
            self.assertIn("name", spec["function"])

    def test_output_cap(self):
        self.registry.add(
            Tool(
                name="chatty",
                description="long output",
                parameters={"type": "object", "properties": {}},
                handler=lambda: "word " * 5000,
                max_tokens=20,
            )
        )
        result = self.call("chatty")
        self.assertIn("output capped", result)
        self.assertLess(len(result), 5000)


class CalcTests(unittest.TestCase):
    def setUp(self):
        self.registry = ToolRegistry(Path.cwd())
        for tool in builtin_tools(Path.cwd()):
            self.registry.add(tool)

    def calc(self, expression):
        return self.registry.call("calc", payload(expression=expression))

    def test_arithmetic(self):
        self.assertEqual(self.calc("2+2*3"), "8")
        self.assertEqual(self.calc("(3+4)*2**3"), "56")
        self.assertEqual(self.calc("2**10"), "1024")
        self.assertEqual(self.calc("10/4"), "2.5")
        self.assertEqual(self.calc("10//4"), "2")

    def test_math_functions_and_constants(self):
        self.assertEqual(self.calc("sqrt(9)"), "3")
        self.assertEqual(self.calc("abs(-3)"), "3")
        self.assertIn("3.14159", self.calc("pi"))

    def test_division_by_zero_is_a_tool_error(self):
        self.assertIn("ERROR", self.calc("1/0"))

    def test_code_execution_is_refused(self):
        self.assertIn("ERROR", self.calc("__import__('os').system('id')"))
        self.assertIn("ERROR", self.calc("(1).real"))
        self.assertIn("ERROR", self.calc("'abc'"))
        self.assertIn("ERROR", self.calc("foo(1)"))
        self.assertIn("ERROR", self.calc("2**5000"))
        self.assertIn("ERROR", self.calc("2+"))


class FileToolTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.workspace = self.root / "work"
        self.workspace.mkdir()
        self.registry = ToolRegistry(self.workspace)
        for tool in builtin_tools(self.workspace):
            self.registry.add(tool)

    def tearDown(self):
        self.tmp.cleanup()

    def test_read_file(self):
        (self.workspace / "note.txt").write_text("hello there", encoding="utf-8")
        result = self.registry.call("read_file", payload(path="note.txt"))
        self.assertIn("hello there", result)
        self.assertIn("note.txt", result)

    def test_read_file_refuses_escape(self):
        (self.root / "outside.txt").write_text("secret", encoding="utf-8")
        for path in ("../outside.txt", str(self.root / "outside.txt")):
            result = self.registry.call("read_file", payload(path=path))
            self.assertIn("escapes the workspace", result)

    def test_read_file_refuses_private_names(self):
        (self.workspace / ".env").write_text("KEY=1", encoding="utf-8")
        (self.workspace / "server.key").write_text("private", encoding="utf-8")
        for path in (".env", "server.key"):
            self.assertIn("private", self.registry.call("read_file", payload(path=path)))

    def test_read_file_refuses_binary(self):
        (self.workspace / "blob.bin").write_bytes(b"a\x00b")
        self.assertIn("binary", self.registry.call("read_file", payload(path="blob.bin")))

    def test_read_file_reports_truncation(self):
        (self.workspace / "big.txt").write_text("a" * 5000, encoding="utf-8")
        result = self.registry.call("read_file", payload(path="big.txt", max_bytes=1024))
        self.assertIn("first 1024 shown", result)

    def test_read_file_on_directory(self):
        (self.workspace / "sub").mkdir()
        self.assertIn("is a directory", self.registry.call("read_file", payload(path="sub")))

    def test_list_dir_hides_private_entries(self):
        (self.workspace / "a.txt").write_text("a", encoding="utf-8")
        (self.workspace / ".hidden").write_text("h", encoding="utf-8")
        (self.workspace / "sub").mkdir()
        result = self.registry.call("list_dir")
        self.assertIn("a.txt", result)
        self.assertIn("sub/", result)
        self.assertNotIn("hidden", result)

    def test_search(self):
        (self.workspace / "a.txt").write_text("one\nneedle here\n", encoding="utf-8")
        (self.workspace / "skip.key").write_text("needle", encoding="utf-8")
        result = self.registry.call("search", payload(pattern="needle"))
        self.assertIn("a.txt:2", result)
        self.assertNotIn("skip.key", result)

    def test_search_invalid_regex_and_no_match(self):
        self.assertIn("invalid regular expression", self.registry.call("search", payload(pattern="[")))
        self.assertIn("no matches", self.registry.call("search", payload(pattern="zzz")))

    def test_search_refuses_escape(self):
        self.assertIn(
            "escapes the workspace",
            self.registry.call("search", payload(pattern="x", path="/etc")),
        )


class CustomToolTests(unittest.TestCase):
    def test_register_function(self):
        with tempfile.TemporaryDirectory() as tmp:
            workspace = Path(tmp)
            module = workspace / "my_tools.py"
            module.write_text(
                "from turns.tools import Tool\n"
                "def register(registry):\n"
                "    registry.add(Tool(name='ping', description='pong', "
                "parameters={'type': 'object', 'properties': {}}, "
                "handler=lambda: 'pong'))\n",
                encoding="utf-8",
            )
            registry = ToolRegistry(workspace)
            added = load_custom_tools(str(module), registry)
            self.assertEqual(added, ["ping"])
            self.assertEqual(registry.call("ping", "{}"), "pong")

    def test_tools_list(self):
        with tempfile.TemporaryDirectory() as tmp:
            workspace = Path(tmp)
            module = workspace / "my_tools.py"
            module.write_text(
                "from turns.tools import Tool\n"
                "TOOLS = [Tool(name='pong', description='ping', "
                "parameters={'type': 'object', 'properties': {}}, "
                "handler=lambda: 'ping')]\n",
                encoding="utf-8",
            )
            registry = ToolRegistry(workspace)
            self.assertEqual(load_custom_tools(str(module), registry), ["pong"])
            self.assertEqual(registry.call("pong", "{}"), "ping")


if __name__ == "__main__":
    unittest.main()
