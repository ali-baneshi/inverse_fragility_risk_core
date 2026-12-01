"""Check the documented RiskConfig defaults against the executable model."""

import ast
import json
import re
import subprocess
import sys
import unittest
from collections import Counter
from dataclasses import asdict
from pathlib import Path

from inverse_fragility.risk_core import RiskConfig
from inverse_fragility.sidecar import POST_FIELDS, POST_ROUTES


class DocumentationContractTests(unittest.TestCase):
    def test_documented_synthetic_trend_matches_executable_demo(self):
        output = subprocess.run([sys.executable, "-m", "examples.pipeline_demo"], check=True,
                                capture_output=True, text=True).stdout
        match = re.search(r"PROTECTED\s*\|\s*med_final=\$\s*(\d+)\s*\|\s*p10_final=\$\s*(\d+)\s*\|\s*med_MaxDD=\s*([\d.]+)%", output)
        self.assertIsNotNone(match)
        median, percentile, drawdown = match.groups()
        guide = Path("docs/03_EMPIRICAL_EXPERIMENTS_AND_FINDINGS.md").read_text(encoding="utf-8")
        section = guide.split("## Experiment 3", 1)[1].split("## Experiment 4", 1)[0]
        self.assertIn(f"`${int(median):,}` (`p10=${int(percentile):,}`) / `{drawdown}%`", section)

    def test_archived_trade_reason_counts_match_experiment(self):
        summary = json.loads(Path("reports/live_paper_summary.json").read_text(encoding="utf-8"))
        reasons = Counter(trade["exit_reason"] for trade in summary["trades"])
        self.assertEqual(summary["metrics"]["trades"], sum(reasons.values()))
        document = Path("docs/03_EMPIRICAL_EXPERIMENTS_AND_FINDINGS.md").read_text(encoding="utf-8")
        expected = ", ".join(f"{reasons[reason]} `{reason}`" for reason in
                             ("MAX_HOLD", "MOMENTUM_FLIP", "END_OF_RUN"))
        self.assertIn(f"{len(summary['trades'])} round trips ({expected} close)", document)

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
        source = ast.parse(Path("inverse_fragility/hyperliquid_paper.py").read_text(encoding="utf-8"))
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

    def test_sidecar_cli_table_lists_every_exact_default_once(self):
        source = ast.parse(Path("inverse_fragility/sidecar.py").read_text(encoding="utf-8"))
        main = next(node for node in source.body if isinstance(node, ast.FunctionDef) and node.name == "main")
        expected = {}
        for call in ast.walk(main):
            if not isinstance(call, ast.Call) or not isinstance(call.func, ast.Attribute):
                continue
            if call.func.attr != "add_argument" or not call.args:
                continue
            option = ast.literal_eval(call.args[0])
            keywords = {item.arg: item.value for item in call.keywords}
            default = keywords.get("default")
            if default is None:
                default = ast.Constant(False if ast.literal_eval(keywords.get("action", ast.Constant(None))) == "store_true" else None)
            expected[option] = ast.unparse(default)
        guide = Path("docs/05_API_CLI_AND_OPERATIONS_GUIDE.md").read_text(encoding="utf-8")
        section = guide.split("### Sidecar options", 1)[1].split("### HTTP routes", 1)[0]
        rows = re.findall(r"^\| `(--[a-z-]+)` \| `([^`]+)` \|", section, flags=re.MULTILINE)
        documented = dict(rows)
        self.assertEqual(len(rows), len(documented), "duplicate sidecar CLI option documentation")
        self.assertEqual(documented, expected)

    def test_http_reference_lists_every_route(self):
        guide = Path("docs/05_API_CLI_AND_OPERATIONS_GUIDE.md").read_text(encoding="utf-8")
        section = guide.split("### HTTP routes", 1)[1].split("The HTTP handler calls", 1)[0]
        routes = re.findall(r"^\| `(?:GET|POST) (/[^`]+)`", section, flags=re.MULTILINE)
        self.assertEqual(set(routes), POST_ROUTES | {"/health"})

    def test_http_reference_lists_exact_allowed_fields(self):
        guide = Path("docs/05_API_CLI_AND_OPERATIONS_GUIDE.md").read_text(encoding="utf-8")
        section = guide.split("| Route | Allowed top-level keys |", 1)[1].split("\n\n", 1)[0]
        rows = re.findall(r"^\| `(/[^`]+)` \| (.*?) \|$", section, flags=re.MULTILINE)
        documented = {route: set(re.findall(r"`([^`]+)`", fields)) for route, fields in rows}
        self.assertEqual(len(rows), len(documented), "duplicate POST schema documentation")
        self.assertEqual(documented, POST_FIELDS)


if __name__ == "__main__":
    unittest.main()
