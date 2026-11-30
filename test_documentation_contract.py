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


if __name__ == "__main__":
    unittest.main()
