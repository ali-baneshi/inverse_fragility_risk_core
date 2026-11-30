"""Check the documented RiskConfig defaults against the executable model."""

import ast
import re
import unittest
from dataclasses import asdict
from pathlib import Path

from risk_core import RiskConfig


class DocumentationContractTests(unittest.TestCase):
    def test_core_api_example_executes_without_phantom_closes(self):
        guide = Path("docs/05_API_CLI_AND_OPERATIONS_GUIDE.md").read_text(encoding="utf-8")
        section = guide.split("## 3. Python Core API", 1)[1]
        example = section.split("```python\n", 1)[1].split("\n```", 1)[0]
        namespace = {}
        exec(compile(example, "docs/05 Python API example", "exec"), namespace)
        core = namespace["core"]
        self.assertFalse(core.fault_halted)
        self.assertEqual(core.positions, [])
        self.assertEqual(core.in_flight, {})
        self.assertGreater(core.sleeves["trend_A"].equity, 10000.0)

    def test_risk_config_table_lists_every_exact_default_once(self):
        guide = Path("docs/05_API_CLI_AND_OPERATIONS_GUIDE.md").read_text(encoding="utf-8")
        section = guide.split("## 2. `RiskConfig` Parameter Reference", 1)[1].split("\n---", 1)[0]
        rows = re.findall(r"^\| `([a-z_]+)` \| `([^`]+)` \|", section, flags=re.MULTILINE)
        documented = {name: ast.literal_eval(value) for name, value in rows}
        self.assertEqual(len(rows), len(documented), "duplicate config documentation")
        self.assertEqual(documented, asdict(RiskConfig()))

    def test_paper_cli_table_lists_every_exact_default_once(self):
        source = ast.parse(Path("hyperliquid_paper.py").read_text(encoding="utf-8"))
        main = next(node for node in source.body if isinstance(node, ast.FunctionDef) and node.name == "main")
        expected = {}
        for call in ast.walk(main):
            if not isinstance(call, ast.Call) or not isinstance(call.func, ast.Attribute):
                continue
            if call.func.attr != "add_argument" or not call.args:
                continue
            option = ast.literal_eval(call.args[0])
            keywords = {item.arg: ast.literal_eval(item.value) for item in call.keywords
                        if item.arg in ("default", "action")}
            expected[option] = keywords.get("default", False if keywords.get("action") == "store_true" else None)
        guide = Path("docs/05_API_CLI_AND_OPERATIONS_GUIDE.md").read_text(encoding="utf-8")
        section = guide.split("### Runner options", 1)[1].split("### Session model", 1)[0]
        rows = re.findall(r"^\| `(--[a-z-]+)` \| `([^`]+)` \|", section, flags=re.MULTILINE)
        documented = {name: ast.literal_eval(value) for name, value in rows}
        self.assertEqual(len(rows), len(documented), "duplicate CLI option documentation")
        self.assertEqual(documented, expected)


if __name__ == "__main__":
    unittest.main()
